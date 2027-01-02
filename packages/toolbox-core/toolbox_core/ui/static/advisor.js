/* Personal Toolbox Shared UI Chassis — D9 Advisor Shell, Resizer, Zero-Leak Proposals & Composer */

import { flashAutofilled } from "./autofill.js";
import { tbIcon } from "./icons.js";
import { copyText, renderMarkdown } from "./markdown.js";
import { fetchMemoryDecks, openRememberDialog } from "./memory.js";
import { animateExit, focusIfFinePointer, rafThrottle } from "./motion.js";
import { showToast } from "./toast.js";

/** @type {{ fetchedAt: number, decks: string[] } | null} */
let _memoryDeckCache = null;

/**
 * Fetch and briefly cache existing Memory deck names for inline proposal pickers.
 * @returns {Promise<string[]>}
 */
async function getCachedMemoryDecks() {
  if (_memoryDeckCache && Date.now() - _memoryDeckCache.fetchedAt < 30000) {
    return _memoryDeckCache.decks;
  }
  const res = await fetchMemoryDecks();
  const names = (res.decks || [])
    .map((d) => String(d?.name || "").trim())
    .filter(Boolean);
  _memoryDeckCache = { fetchedAt: Date.now(), decks: names };
  return names;
}

/**
 * Normalize a `save_memory_card` proposal payload into displayable card entries.
 * @param {Record<string, any>} payload
 * @returns {{ deck: string, cards: Array<Record<string, any>> }}
 */
function normalizeMemoryProposalPreview(payload) {
  const p = payload && typeof payload === "object" ? payload : {};
  const deck = String(p.deck || "General").trim() || "General";
  if (Array.isArray(p.cards) && p.cards.length) {
    return {
      deck,
      cards: p.cards.filter((c) => c && typeof c === "object" && String(c.front || "").trim()),
    };
  }
  if (String(p.front || "").trim()) {
    return {
      deck,
      cards: [p],
    };
  }
  return { deck, cards: [] };
}

/**
 * @typedef {object} PaneResizerOptions
 * @property {HTMLElement | null} [resizer]
 * @property {HTMLElement | null} [container]
 * @property {string} [cssVar]
 * @property {string} [storageKey]
 * @property {number} [minPx]
 * @property {number} [maxRatio]
 * @property {number} [minMainPx]
 * @property {number | null} [defaultWidth]
 * @property {"pixels" | "percent" | string} [mode]
 * @property {number} [minPct]
 * @property {number} [maxPct]
 * @property {number} [defaultPct]
 * @property {((value: number | null) => void) | null} [onResize]
 */

/**
 * @typedef {object} PaneResizerController
 * @property {() => void} reset
 * @property {(v: number) => number | void} setValue
 * @property {() => void} destroy
 */

/**
 * @typedef {object} AdvisorDrawerOptions
 * @property {HTMLElement | null} [layout]
 * @property {HTMLElement | null} [pane]
 * @property {HTMLElement | null} [scrim]
 * @property {HTMLElement | null} [toggleBtn]
 * @property {HTMLElement | null} [closeBtn]
 * @property {HTMLElement | null} [appShell]
 * @property {string} [storageKeyOpen]
 * @property {number} [breakpointPx]
 * @property {(() => void) | null} [onOpen]
 * @property {(() => void) | null} [onClose]
 */

/**
 * @typedef {object} AdvisorDrawerController
 * @property {() => boolean} isOpen
 * @property {(nextOpen: boolean, opts?: { persist?: boolean, restoreFocus?: boolean }) => void} setOpen
 * @property {() => void} toggle
 * @property {() => void} destroy
 */

/**
 * @typedef {object} SanitizedProposalResult
 * @property {string} text
 * @property {boolean} buildingProposal
 * @property {number} pendingCount
 * @property {string[]} titles
 * @property {string[]} malformedBlocks
 */

/**
 * @typedef {object} PendingPlaceholderInput
 * @property {boolean} [buildingProposal]
 * @property {number} [pendingCount]
 * @property {readonly string[]} [titles]
 */

/**
 * @typedef {object} ProposalEnvelope
 * @property {string} [id]
 * @property {string} [action]
 * @property {string} [action_type]
 * @property {string} [proposal_type]
 * @property {string} [actionLabel]
 * @property {string} [_selectedDeck]
 * @property {string} [title]
 * @property {string} [summary]
 * @property {string} [state]
 * @property {string} [status]
 * @property {string} [message_id]
 * @property {boolean} [canUndo]
 * @property {number} [undoWindowMs]
 * @property {Record<string, any>} [payload]
 * @property {Record<string, any>} [meta]
 * @property {string | number | Date} [undo_expires_at]
 * @property {string} [malformedRaw]
 * @property {string} [raw]
 */

/**
 * @typedef {HTMLElement & { setProposalState?: (nextState: string) => void }} ProposalCardElement
 */

/**
 * @typedef {object} RenderProposalCardOptions
 * @property {((proposal: ProposalEnvelope, card: ProposalCardElement) => Promise<any> | any) | null} [onApply]
 * @property {((proposal: ProposalEnvelope, card: ProposalCardElement) => Promise<any> | any) | null} [onDismiss]
 * @property {((proposal: ProposalEnvelope, card: ProposalCardElement) => Promise<any> | any) | null} [onUndo]
 * @property {number} [undoWindowMs]
 * @property {((proposal: ProposalEnvelope, state: string) => Node | null | undefined) | null} [renderPreview]
 * @property {((card: ProposalCardElement, proposal: ProposalEnvelope, state: string) => void) | null} [decorateCard]
 * @property {boolean | ((proposal: ProposalEnvelope) => boolean) | null} [canUndo]
 */

/**
 * @typedef {object} ProposalBatchBarOptions
 * @property {(() => Promise<any> | any) | null} [onApplyAll]
 * @property {(() => Promise<any> | any) | null} [onDismissAll]
 */

/**
 * @typedef {object} ChatComposerOptions
 * @property {HTMLTextAreaElement | null} [textarea]
 * @property {HTMLFormElement | null} [form]
 * @property {((value: string) => any) | null} [onSubmit]
 * @property {((files: File[]) => any) | null} [onPasteFiles]
 * @property {((markdownTable: string) => any) | null} [onTablePaste]
 */

/**
 * @typedef {object} ChatComposerController
 * @property {() => void} resize
 * @property {() => void} destroy
 */

/**
 * @typedef {object} ChatAutoScrollController
 * @property {(force?: boolean) => void} scrollToBottom
 * @property {() => boolean} isFollowing
 * @property {() => void} reset
 * @property {() => void} destroy
 */

/**
 * @typedef {object} LiveActivityOptions
 * @property {string} [text]
 * @property {number} [startedAt]
 * @property {boolean} [active]
 */

/**
 * @typedef {object} LiveActivityHandle
 * @property {() => void} stop
 */

/**
 * @typedef {object} RenderTurnFooterOptions
 * @property {string} [text]
 * @property {string} [model]
 * @property {((text: string) => Promise<any> | any) | null} [onCopy]
 * @property {(() => any) | null} [onRetry]
 */

/**
 * @typedef {object} ToolTraceStep
 * @property {number | string} [index]
 * @property {string} [tool]
 * @property {string} [label]
 * @property {string} [summary]
 * @property {string} [detail]
 * @property {number | string} [duration]
 * @property {string} [state]
 */

/**
 * @typedef {object} AdvisorThread
 * @property {string} id
 * @property {string} [title]
 * @property {string} [display_title]
 * @property {string} [created_at]
 * @property {string} [updated_at]
 * @property {number} [message_count]
 * @property {AdvisorMessage[]} [messages]
 * @property {ProposalEnvelope[]} [proposals]
 */

/**
 * @typedef {object} AdvisorMessage
 * @property {string} [id]
 * @property {string} role
 * @property {string} [content]
 * @property {string} [model]
 * @property {ProposalEnvelope[]} [proposals]
 * @property {ToolTraceStep[]} [steps]
 * @property {ToolTraceStep[]} [tool_trace]
 * @property {ToolTraceStep[]} [tool_steps]
 */

/**
 * @typedef {string | { label: string, prompt?: string, extraCtx?: Record<string, any> } | readonly [string, string]} StarterPromptItem
 */

/**
 * @typedef {object} AdvisorRequestContext
 * @property {string} message
 * @property {string} threadId
 * @property {Record<string, any>} extraCtx
 */

/**
 * @typedef {object} AdvisorHeadersContext
 * @property {string} threadId
 * @property {string} kind
 * @property {string} [message]
 * @property {Record<string, any>} [extraCtx]
 */

/**
 * @typedef {(type: string, payload: Record<string, any>) => void} SSEEventHandler
 */

/**
 * @typedef {object} OpenWithPromptOptions
 * @property {boolean} [autoSend]
 * @property {boolean} [focus]
 * @property {boolean} [flash]
 * @property {Record<string, any>} [extraCtx]
 */

/**
 * @typedef {object} AdvisorControllerState
 * @property {boolean} streaming
 * @property {string} activeThreadId
 * @property {AdvisorThread[]} threads
 * @property {AdvisorMessage[]} messages
 * @property {boolean} loaded
 */

/**
 * @typedef {object} AdvisorControllerOptions
 * @property {HTMLElement | null} [messagesEl]
 * @property {HTMLFormElement | null} [formEl]
 * @property {HTMLTextAreaElement | null} [inputEl]
 * @property {HTMLButtonElement | null} [sendBtn]
 * @property {HTMLButtonElement | null} [stopBtn]
 * @property {HTMLElement | null} [activityEl]
 * @property {HTMLElement | null} [statusEl]
 * @property {HTMLSelectElement | null} [threadSelectEl]
 * @property {HTMLElement | null} [threadBarEl]
 * @property {HTMLElement | null} [newThreadBtn]
 * @property {HTMLElement | null} [deleteThreadBtn]
 * @property {HTMLElement | null} [starterPromptsEl]
 * @property {HTMLElement | null} [contextSubtitleEl]
 * @property {AdvisorDrawerController | null} [drawerCtrl]
 * @property {string} [fenceTag]
 * @property {boolean} [useThreads]
 * @property {string} [defaultThreadTitle]
 * @property {boolean} [hideThreadBarWhenSingle]
 * @property {boolean} [reloadThreadOnDone]
 * @property {number} [cancelGraceMs]
 * @property {number} [undoWindowMs]
 * @property {string | ((ctx: AdvisorRequestContext) => string)} [streamUrl]
 * @property {string | ((ctx: { threadId: string }) => string)} [cancelUrl]
 * @property {string | ((proposal: ProposalEnvelope) => string)} [applyProposalUrl]
 * @property {string | ((proposals: ProposalEnvelope[]) => string)} [batchApplyUrl]
 * @property {string | ((proposal: ProposalEnvelope | null) => string)} [dismissUrl]
 * @property {string | ((proposal: ProposalEnvelope) => string)} [undoProposalUrl]
 * @property {string} [threadsUrl]
 * @property {(() => string) | null} [getThreadsUrl]
 * @property {((threadId: string) => string) | null} [getThreadMessagesUrl]
 * @property {(() => Record<string, any>) | null} [getCreateThreadBody]
 * @property {((thread: AdvisorThread) => string) | null} [formatThreadOption]
 * @property {((thread: AdvisorThread) => Promise<boolean> | boolean) | null} [confirmDeleteThread]
 * @property {((threads: AdvisorThread[], activeThreadId: string) => void) | null} [onThreadsChanged]
 * @property {((ctx: AdvisorRequestContext) => Record<string, any>) | null} [getRequestBody]
 * @property {((ctx: { threadId: string }) => Record<string, any>) | null} [getCancelBody]
 * @property {((ctx: AdvisorHeadersContext) => Record<string, string>) | null} [getHeaders]
 * @property {readonly StarterPromptItem[] | (() => readonly StarterPromptItem[]) | null} [starterPrompts]
 * @property {(() => Node | string | null | undefined) | null} [renderEmptyState]
 * @property {string} [quickPromptSelector]
 * @property {Document | HTMLElement | null} [quickPromptRoot]
 * @property {(() => void) | null} [onContextRefresh]
 * @property {((container: HTMLElement, text: string) => void)} [renderMarkdownFn]
 * @property {((msg: AdvisorMessage) => HTMLElement | null | undefined) | null} [renderUserBubble]
 * @property {((footerEl: HTMLElement, msg: AdvisorMessage, bodyEl: HTMLElement) => void) | null} [decorateTurnFooter]
 * @property {((step: ToolTraceStep) => string) | null} [formatToolStep]
 * @property {((steps: ToolTraceStep[], live: boolean) => string) | null} [formatToolSummary]
 * @property {((proposal: ProposalEnvelope) => ProposalEnvelope) | null} [formatProposal]
 * @property {((proposal: ProposalEnvelope, state: string) => Node | null | undefined) | null} [renderProposalPreview]
 * @property {((card: ProposalCardElement, proposal: ProposalEnvelope, state: string) => void) | null} [decorateProposalCard]
 * @property {boolean | ((proposal: ProposalEnvelope) => boolean) | null} [canUndoProposal]
 * @property {((proposal: ProposalEnvelope, messageId: string) => Record<string, any>) | null} [getApplyBody]
 * @property {((proposalOrIds: ProposalEnvelope | string[], messageId: string) => Record<string, any>) | null} [getDismissBody]
 * @property {((proposals: ProposalEnvelope[], messageId: string) => Record<string, any>) | null} [getBatchApplyBody]
 * @property {((proposal: ProposalEnvelope, data: Record<string, any>) => Promise<boolean | void> | boolean | void) | null} [onProposalApplied]
 * @property {((proposal: ProposalEnvelope, data: Record<string, any>) => Promise<boolean | void> | boolean | void) | null} [onProposalUndone]
 * @property {((message: string, opts?: Record<string, any>) => any) | null} [notify]
 * @property {((refreshHints: string[], data?: Record<string, any>) => Promise<any> | any) | null} [onDataChanged]
 * @property {SSEEventHandler | null} [onEvent]
 * @property {((files: File[]) => any) | null} [onPasteFiles]
 * @property {((markdownTable: string) => any) | null} [onTablePaste]
 * @property {((resp: Response) => any) | null} [onUnauthorized]
 * @property {((url: string, opts?: RequestInit) => Promise<Response>) | null} [fetchImpl]
 */

/**
 * @typedef {object} AdvisorController
 * @property {(rawMessage?: string, extraCtx?: Record<string, any>) => Promise<void>} send
 * @property {() => Promise<void>} stop
 * @property {() => boolean} isStreaming
 * @property {() => string} getThreadId
 * @property {() => Promise<AdvisorThread[] | void>} loadThreads
 * @property {(opts?: { force?: boolean }) => Promise<AdvisorThread[] | void>} ensureLoaded
 * @property {(threadId: string) => Promise<void>} selectThread
 * @property {() => Promise<AdvisorThread | null>} createThread
 * @property {(threadId?: string) => Promise<void>} deleteThread
 * @property {() => void} renderStarterPrompts
 * @property {() => void} refreshPrompts
 * @property {(prompt: string, optsOrExtraCtx?: OpenWithPromptOptions & Record<string, any>) => Promise<void>} openWithPrompt
 * @property {(text: string, opts?: { focus?: boolean, flash?: boolean }) => void} prefill
 * @property {(text: string) => void} setContextSubtitle
 * @property {() => AdvisorControllerState} getState
 * @property {() => AdvisorMessage[]} getMessages
 * @property {() => AdvisorThread[]} getThreads
 * @property {() => void} clear
 * @property {() => void} destroy
 */

/**
 * @param {unknown} value
 * @returns {string}
 */
function escapeRegExp(value) {
  return String(value || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/**
 * @param {EventTarget | null} target
 * @returns {boolean}
 */
function isEditableElement(target) {
  if (!target) return false;
  const el = /** @type {HTMLElement} */ (target);
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || Boolean(el.isContentEditable);
}

/**
 * @returns {number}
 */
function nowMs() {
  return typeof performance !== "undefined" && typeof performance.now === "function"
    ? performance.now()
    : Date.now();
}

/**
 * Insert `node` before `refNode` inside `parent`, falling back cleanly in minimal
 * test DOM shims that omit `insertBefore`.
 * @param {HTMLElement} parent
 * @param {Node} node
 * @param {Node | null} [refNode=null]
 * @returns {void}
 */
function insertBeforeSafe(parent, node, refNode = null) {
  if (refNode && typeof parent.insertBefore === "function") {
    parent.insertBefore(node, refNode);
    return;
  }
  const fakeParent = /** @type {HTMLElement & { children?: any[] }} */ (parent);
  if (refNode && Array.isArray(fakeParent.children)) {
    const idx = fakeParent.children.indexOf(refNode);
    if (idx >= 0) {
      if (node && typeof node === "object") {
        /** @type {any} */ (node).parentNode = parent;
      }
      fakeParent.children.splice(idx, 0, node);
      return;
    }
  }
  parent.append(node);
}

/**
 * Initialize a 1px hairline split-pane resizer (Group A pixel width or Group B Studio %).
 * Enforces touch-action: none, pointer capture + pointercancel, keyboard arrows/Home/End,
 * dblclick reset, and localStorage persistence.
 *
 * @param {PaneResizerOptions} [options]
 * @returns {PaneResizerController}
 */
export function initPaneResizer({
  resizer = null,
  container = null,
  cssVar = "--advisor-width",
  storageKey = "",
  minPx = 340,
  maxRatio = 0.72,
  minMainPx = 360,
  defaultWidth = null,
  mode = "pixels",
  minPct = 32,
  maxPct = 68,
  defaultPct = 50,
  onResize = null,
} = {}) {
  if (!resizer || !container) {
    return { reset() {}, setValue() {}, destroy() {} };
  }

  const resizerEl = resizer;
  const containerEl = container;
  resizerEl.style.touchAction = "none";

  /**
   * @param {number} px
   * @returns {number}
   */
  function clampPixels(px) {
    const total = containerEl.getBoundingClientRect().width || window.innerWidth || 1200;
    const maxPx = Math.max(460, Math.min(Math.floor(maxRatio * total), total - minMainPx));
    return Math.round(Math.max(minPx, Math.min(maxPx, px)));
  }

  /**
   * @param {number} pct
   * @returns {number}
   */
  function clampPct(pct) {
    return Math.round(Math.max(minPct, Math.min(maxPct, pct)));
  }

  /**
   * @param {number} val
   * @param {boolean} [persist=true]
   * @returns {number}
   */
  function applyValue(val, persist = true) {
    if (mode === "percent") {
      const clamped = clampPct(val);
      containerEl.style.setProperty(cssVar, String(clamped));
      resizerEl.setAttribute("aria-valuenow", String(clamped));
      resizerEl.setAttribute("aria-valuemin", String(minPct));
      resizerEl.setAttribute("aria-valuemax", String(maxPct));
      if (persist && storageKey) {
        try {
          localStorage.setItem(storageKey, String(clamped));
        } catch {
          // ignore storage quota errors
        }
      }
      if (typeof onResize === "function") onResize(clamped);
      return clamped;
    }

    const clamped = clampPixels(val);
    containerEl.style.setProperty(cssVar, `${clamped}px`);
    resizerEl.setAttribute("aria-valuenow", String(clamped));
    resizerEl.setAttribute("aria-valuemin", String(minPx));
    if (persist && storageKey) {
      try {
        localStorage.setItem(storageKey, String(clamped));
      } catch {
        // ignore storage quota errors
      }
    }
    if (typeof onResize === "function") onResize(clamped);
    return clamped;
  }

  function reset() {
    if (storageKey) {
      try {
        localStorage.removeItem(storageKey);
      } catch {
        // ignore
      }
    }
    if (mode === "percent") {
      applyValue(defaultPct, false);
    } else if (defaultWidth) {
      applyValue(defaultWidth, false);
    } else {
      containerEl.style.removeProperty(cssVar);
      resizerEl.removeAttribute("aria-valuenow");
      if (typeof onResize === "function") onResize(null);
    }
  }

  // Restore saved width on init
  if (storageKey) {
    try {
      const saved = Number(localStorage.getItem(storageKey));
      if (Number.isFinite(saved) && saved > 0) {
        applyValue(saved, false);
      }
    } catch {
      // ignore
    }
  }

  /** @type {number | null} */
  let activePointerId = null;
  /** @type {DOMRect | null} */
  let dragRect = null;
  /** @type {number | null} */
  let lastDraggedValue = null;

  /**
   * @param {number | null} val
   * @returns {void}
   */
  function persistValue(val) {
    if (!storageKey || val === null || !Number.isFinite(val)) return;
    try {
      localStorage.setItem(storageKey, String(val));
    } catch {
      // ignore storage quota errors
    }
  }

  const applyDragClientX = rafThrottle(
    /** @param {number} clientX */ (clientX) => {
      const rect = dragRect && dragRect.width > 0 ? dragRect : containerEl.getBoundingClientRect();
      if (rect.width <= 0) return;
      if (mode === "percent") {
        const relX = clientX - rect.left;
        const pct = (relX / rect.width) * 100;
        lastDraggedValue = applyValue(pct, false);
      } else {
        const px = clientX - rect.left;
        lastDraggedValue = applyValue(px, false);
      }
    },
  );

  /** @param {PointerEvent} e */
  const onPointerDown = (e) => {
    if (e.button !== 0 && e.pointerType === "mouse") return;
    activePointerId = e.pointerId;
    dragRect = containerEl.getBoundingClientRect();
    lastDraggedValue = null;
    resizerEl.classList.add("dragging");
    try {
      resizerEl.setPointerCapture(e.pointerId);
    } catch {
      // ignore synthetic events
    }
    e.preventDefault();
  };

  /** @param {PointerEvent} e */
  const onPointerMove = (e) => {
    if (activePointerId === null || e.pointerId !== activePointerId) return;
    applyDragClientX(e.clientX);
  };

  /** @param {PointerEvent} e */
  const endDrag = (e) => {
    if (activePointerId === null) return;
    if (e && e.pointerId !== undefined && e.pointerId !== activePointerId) return;
    applyDragClientX.flush();
    persistValue(lastDraggedValue);
    lastDraggedValue = null;
    dragRect = null;
    try {
      if (resizerEl.hasPointerCapture?.(activePointerId)) {
        resizerEl.releasePointerCapture(activePointerId);
      }
    } catch {
      // ignore
    }
    activePointerId = null;
    resizerEl.classList.remove("dragging");
  };

  /** @param {KeyboardEvent} e */
  const onKeyDown = (e) => {
    const step = e.shiftKey ? (mode === "percent" ? 6 : 64) : mode === "percent" ? 2 : 24;
    const current = Number(resizerEl.getAttribute("aria-valuenow")) || (mode === "percent" ? defaultPct : 480);
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      applyValue(current - step, true);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      applyValue(current + step, true);
    } else if (e.key === "Home") {
      e.preventDefault();
      applyValue(mode === "percent" ? minPct : minPx, true);
    } else if (e.key === "End") {
      e.preventDefault();
      applyValue(mode === "percent" ? maxPct : window.innerWidth, true);
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      reset();
    }
  };

  const onDblClick = () => reset();

  resizerEl.addEventListener("pointerdown", onPointerDown);
  resizerEl.addEventListener("pointermove", onPointerMove);
  resizerEl.addEventListener("pointerup", endDrag);
  resizerEl.addEventListener("pointercancel", endDrag);
  resizerEl.addEventListener("lostpointercapture", endDrag);
  resizerEl.addEventListener("keydown", onKeyDown);
  resizerEl.addEventListener("dblclick", onDblClick);

  return {
    reset,
    setValue: (v) => applyValue(v, true),
    destroy() {
      applyDragClientX.cancel();
      resizerEl.removeEventListener("pointerdown", onPointerDown);
      resizerEl.removeEventListener("pointermove", onPointerMove);
      resizerEl.removeEventListener("pointerup", endDrag);
      resizerEl.removeEventListener("pointercancel", endDrag);
      resizerEl.removeEventListener("lostpointercapture", endDrag);
      resizerEl.removeEventListener("keydown", onKeyDown);
      resizerEl.removeEventListener("dblclick", onDblClick);
    },
  };
}

/**
 * Initialize Group A left AI Advisor drawer & desktop split-pane open/close state,
 * syncing aria-expanded, mobile overlay scrim, Esc, Cmd/Ctrl+., and outside-input `a`.
 *
 * @param {AdvisorDrawerOptions} [options]
 * @returns {AdvisorDrawerController}
 */
export function initAdvisorDrawer({
  layout = null,
  pane = null,
  scrim = null,
  toggleBtn = null,
  closeBtn = null,
  appShell = null,
  storageKeyOpen = "",
  breakpointPx = 960,
  onOpen = null,
  onClose = null,
} = {}) {
  if (!layout || !pane) {
    return { isOpen: () => false, setOpen() {}, toggle() {}, destroy() {} };
  }

  const layoutEl = layout;
  const paneEl = pane;
  const isMobile = () => window.innerWidth <= breakpointPx;
  const mainPane = /** @type {HTMLElement | null} */ (
    layoutEl.querySelector?.(".workspace-main, .main-pane") || null
  );
  let open = !isMobile();

  if (storageKeyOpen && !isMobile()) {
    try {
      const saved = localStorage.getItem(storageKeyOpen);
      if (saved === "0" || saved === "false") open = false;
      else if (saved === "1" || saved === "true") open = true;
    } catch {
      // ignore
    }
  }

  /** @param {{ animate?: boolean }} [opts] */
  function syncDom({ animate = false } = {}) {
    const mobile = isMobile();
    layoutEl.classList.toggle("advisor-collapsed", !open);
    if (toggleBtn) toggleBtn.setAttribute("aria-expanded", String(open));

    if (mobile) {
      paneEl.inert = !open;
      if (mainPane) mainPane.inert = open;
    } else {
      paneEl.inert = false;
      if (mainPane) mainPane.inert = false;
    }

    if (scrim) {
      if (open && mobile) {
        scrim.removeAttribute("data-closing");
        scrim.hidden = false;
      } else if (animate && !scrim.hidden) {
        animateExit(
          scrim,
          () => {
            if (!open || !isMobile()) scrim.hidden = true;
          },
          { attr: "data-closing", timeoutMs: 220 },
        );
      } else {
        scrim.removeAttribute("data-closing");
        scrim.hidden = true;
      }
    }
  }

  function restoreTriggerFocus() {
    if (!toggleBtn || typeof toggleBtn.focus !== "function") return;
    try {
      toggleBtn.focus({ preventScroll: true });
    } catch {
      toggleBtn.focus();
    }
  }

  /**
   * @param {boolean} nextOpen
   * @param {{ persist?: boolean, restoreFocus?: boolean }} [opts]
   * @returns {void}
   */
  function setOpen(nextOpen, { persist = true, restoreFocus = false } = {}) {
    const target = Boolean(nextOpen);
    const changed = target !== open;
    const focusWasInsidePane =
      !target &&
      typeof document !== "undefined" &&
      document.activeElement &&
      paneEl.contains(document.activeElement);

    open = target;
    syncDom({ animate: changed });

    if (persist && storageKeyOpen && !isMobile()) {
      try {
        localStorage.setItem(storageKeyOpen, open ? "1" : "0");
      } catch {
        // ignore
      }
    }
    if (changed) {
      if (!open && (restoreFocus || (focusWasInsidePane && isMobile()))) {
        restoreTriggerFocus();
      }
      if (open && typeof onOpen === "function") onOpen();
      if (!open && typeof onClose === "function") onClose();
    }
  }

  const onToggleClick = () => setOpen(!open);
  const onCloseClick = () => setOpen(false, { restoreFocus: isMobile() });
  const onScrimClick = () => setOpen(false, { restoreFocus: true });
  const onResize = rafThrottle(() => syncDom({ animate: false }));

  /** @param {KeyboardEvent} e */
  const onKeyDown = (e) => {
    if (appShell?.hidden) return;
    if (document.querySelector("dialog:modal")) return;

    if (e.key === "Escape" && open && isMobile()) {
      e.preventDefault();
      setOpen(false, { restoreFocus: true });
      return;
    }
    if ((e.metaKey || e.ctrlKey) && e.key === ".") {
      e.preventDefault();
      setOpen(!open);
      return;
    }
    if (e.key === "a" && !e.metaKey && !e.ctrlKey && !e.altKey && !isEditableElement(e.target)) {
      e.preventDefault();
      setOpen(!open);
    }
  };

  if (toggleBtn) toggleBtn.addEventListener("click", onToggleClick);
  if (closeBtn) closeBtn.addEventListener("click", onCloseClick);
  if (scrim) scrim.addEventListener("click", onScrimClick);
  window.addEventListener("resize", onResize);
  document.addEventListener("keydown", onKeyDown);

  syncDom({ animate: false });

  /** @type {number | null} */
  let readyRafId = null;
  if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
    readyRafId = window.requestAnimationFrame(() => {
      readyRafId = null;
      layoutEl.dataset.drawerReady = "true";
    });
  } else {
    layoutEl.dataset.drawerReady = "true";
  }

  return {
    isOpen: () => open,
    setOpen,
    toggle: () => setOpen(!open),
    destroy() {
      if (readyRafId !== null && typeof window !== "undefined" && typeof window.cancelAnimationFrame === "function") {
        window.cancelAnimationFrame(readyRafId);
        readyRafId = null;
      }
      delete layoutEl.dataset.drawerReady;
      onResize.cancel();
      paneEl.inert = false;
      if (mainPane) mainPane.inert = false;
      if (toggleBtn) toggleBtn.removeEventListener("click", onToggleClick);
      if (closeBtn) closeBtn.removeEventListener("click", onCloseClick);
      if (scrim) scrim.removeEventListener("click", onScrimClick);
      window.removeEventListener("resize", onResize);
      document.removeEventListener("keydown", onKeyDown);
    },
  };
}

const TITLE_PEEK_RE = /"title"\s*:\s*"((?:[^"\\]|\\.){1,120})"/;

/**
 * @param {string} block
 * @returns {string}
 */
function peekProposalTitle(block) {
  const m = TITLE_PEEK_RE.exec(block);
  if (!m) return "";
  try {
    return String(JSON.parse(`"${m[1]}"`)).trim();
  } catch {
    return m[1].trim();
  }
}

/**
 * Frontend mirror of toolbox_core.sandbox.StreamingProposalSanitizer.
 * Strips complete/unclosed fenced `<fenceTag>` blocks and holds back partial trailing fence prefixes
 * down to a single backtick so raw proposal JSON never flickers in chat prose.
 *
 * @param {string} rawText
 * @param {string} fenceTag
 * @param {{ isFinal?: boolean }} [options]
 * @returns {SanitizedProposalResult}
 */
export function sanitizeStreamingProposals(rawText, fenceTag, { isFinal = false } = {}) {
  const source = String(rawText || "");
  const cleanTag = String(fenceTag || "toolbox-proposal").trim().toLowerCase();
  const marker = `\`\`\`${cleanTag}`;
  const escaped = escapeRegExp(cleanTag);
  const completeRe = new RegExp(`\`\`\`${escaped}(?:[ \\t]*(?:\\r?\\n|\\{|\\[))[\\s\\S]*?\`\`\``, "gi");
  const openRe = new RegExp(`\`\`\`${escaped}(?:[ \\t]*(?:\\r?\\n|\\{|\\[|$))`, "i");

  /** @type {string[]} */
  const titles = [];
  /** @type {string[]} */
  const malformedBlocks = [];
  let pendingCount = 0;
  let buildingProposal = false;

  let cleaned = source.replace(completeRe, (match) => {
    pendingCount += 1;
    const title = peekProposalTitle(match);
    if (title) titles.push(title);
    if (isFinal) {
      const inner = match
        .replace(new RegExp(`^\`\`\`${escaped}[ \\t]*\\r?\\n?`, "i"), "")
        .replace(/```$/, "")
        .trim();
      try {
        JSON.parse(inner);
      } catch {
        malformedBlocks.push(inner || match);
      }
    }
    return "";
  });

  const openMatch = openRe.exec(cleaned);
  if (openMatch) {
    const tail = cleaned.slice(openMatch.index);
    const title = peekProposalTitle(tail);
    if (title) titles.push(title);
    if (isFinal) {
      malformedBlocks.push(tail.trim());
    } else {
      buildingProposal = true;
      pendingCount += 1;
    }
    cleaned = cleaned.slice(0, openMatch.index);
  } else if (!isFinal) {
    const lower = cleaned.toLowerCase();
    const maxLen = Math.min(marker.length, cleaned.length);
    for (let k = maxLen; k >= 1; k -= 1) {
      if (marker.startsWith(lower.slice(-k))) {
        cleaned = cleaned.slice(0, cleaned.length - k);
        if (k >= Math.min(6, marker.length)) {
          buildingProposal = true;
        }
        break;
      }
    }
  }

  return {
    text: isFinal ? cleaned.trim() : cleaned,
    buildingProposal: !isFinal && (buildingProposal || pendingCount > 0),
    pendingCount,
    titles,
    malformedBlocks,
  };
}

/**
 * Sync the pulsing pending-proposal placeholder with mandatory `else` re-hide guard
 * so a false-positive prefix never strands a zombie spinner card.
 *
 * @param {HTMLElement | null | undefined} container
 * @param {PendingPlaceholderInput | null | undefined} sanitized
 * @returns {void}
 */
export function syncPendingProposalPlaceholder(container, sanitized) {
  if (!container) return;
  let placeholder = /** @type {HTMLElement | null} */ (
    container.querySelector(".tb-proposal-pending-slot")
  );
  if (sanitized?.buildingProposal) {
    const key = `${sanitized.pendingCount || 1}:${(sanitized.titles || []).join("|")}`;
    if (!placeholder) {
      placeholder = document.createElement("article");
      placeholder.className = "tb-proposal proposal-card proposal-pending tb-proposal-pending-slot";
      placeholder.dataset.state = "building";
      container.append(placeholder);
    }
    if (placeholder.dataset.dedupeKey !== key) {
      placeholder.dataset.dedupeKey = key;
      placeholder.hidden = false;
      const head = document.createElement("div");
      head.className = "tb-proposal-head";
      const spinner = document.createElement("progress");
      spinner.className = "tb-spinner tb-spinner-sm";
      spinner.setAttribute("aria-label", "Drafting proposal");
      const label = document.createElement("span");
      const lastTitle = sanitized.titles?.[sanitized.titles.length - 1];
      label.textContent = lastTitle
        ? `Drafting proposal: ${lastTitle}...`
        : "Drafting proposal…";
      head.append(spinner, label);
      placeholder.replaceChildren(head);
    }
  } else if (placeholder) {
    // Mandatory else branch: re-hide and clear dedupe key when buildingProposal flips false
    placeholder.hidden = true;
    placeholder.dataset.dedupeKey = "";
  }
}

/**
 * @param {unknown} raw
 * @returns {number | null}
 */
function parseTimestampMs(raw) {
  if (raw === null || raw === undefined || raw === "") return null;
  if (raw instanceof Date) {
    const ms = raw.getTime();
    return Number.isFinite(ms) ? ms : null;
  }
  if (typeof raw === "number") {
    if (!Number.isFinite(raw)) return null;
    if (raw <= 0) return 0;
    return raw < 1e12 ? raw * 1000 : raw;
  }
  const text = String(raw).trim();
  if (!text) return null;
  if (/^-?\d+(?:\.\d+)?$/.test(text)) {
    const num = Number(text);
    if (!Number.isFinite(num)) return null;
    if (num <= 0) return 0;
    return num < 1e12 ? num * 1000 : num;
  }
  const isoCandidate = /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(text)
    ? `${text.replace(" ", "T")}Z`
    : text;
  const parsed = Date.parse(isoCandidate);
  return Number.isFinite(parsed) ? parsed : null;
}

/**
 * @param {ProposalEnvelope | null | undefined} proposal
 * @param {number} baseUndoWindowMs
 * @returns {number}
 */
function resolveRemainingUndoMs(proposal, baseUndoWindowMs) {
  const baseMs = Number.isFinite(Number(baseUndoWindowMs)) ? Math.max(0, Number(baseUndoWindowMs)) : 0;
  if (baseMs <= 0) return 0;
  if (proposal?.meta?.undoable === false || proposal?.canUndo === false) return 0;
  const rawExpiry = proposal?.meta?.undo_expires_at ?? proposal?.undo_expires_at;
  if (rawExpiry !== null && rawExpiry !== undefined && rawExpiry !== "") {
    const expiresMs = parseTimestampMs(rawExpiry);
    if (expiresMs !== null) {
      return Math.max(0, Math.round(expiresMs - Date.now()));
    }
  }
  return baseMs;
}

/**
 * Render a 5-state Canonical Proposal Card:
 * building -> ready -> applying -> applied (with 10s compensating Undo!) / dismissed / undone / malformed.
 *
 * @param {ProposalEnvelope} proposal
 * @param {RenderProposalCardOptions} [options]
 * @returns {ProposalCardElement}
 */
export function renderProposalCard(
  proposal,
  {
    onApply = null,
    onDismiss = null,
    onUndo = null,
    undoWindowMs = 10000,
    renderPreview = null,
    decorateCard = null,
    canUndo = null,
  } = {},
) {
  if (proposal?.state === "malformed" || proposal?.malformedRaw) {
    const details = /** @type {ProposalCardElement} */ (document.createElement("details"));
    details.className = "proposal-malformed tb-proposal-malformed";
    const summary = document.createElement("summary");
    summary.textContent = proposal.title || "Malformed proposal";
    const pre = document.createElement("pre");
    pre.textContent = String(proposal.malformedRaw || proposal.raw || "");
    details.append(summary, pre);
    return details;
  }

  const card = /** @type {ProposalCardElement} */ (document.createElement("article"));
  card.className = "tb-proposal proposal-card";
  if (proposal?.id) card.dataset.proposalId = String(proposal.id);

  const effectiveUndoWindowMs =
    typeof proposal?.undoWindowMs === "number" ? proposal.undoWindowMs : undoWindowMs;

  let state = String(proposal?.state || proposal?.status || "ready").toLowerCase();
  if (state === "pending") state = "ready";
  /** @type {number | null} */
  let undoTimerId = null;
  let undoRemaining =
    state === "applied"
      ? resolveRemainingUndoMs(proposal, effectiveUndoWindowMs)
      : Math.max(0, Number(effectiveUndoWindowMs) || 0);
  let undoStarted = 0;
  let hovered = false;
  let focused = false;
  /** @type {AbortController | null} */
  let renderAbort = null;

  const clearUndoTimer = () => {
    if (undoTimerId !== null) {
      window.clearTimeout(undoTimerId);
      undoTimerId = null;
    }
  };

  const isUndoAllowed = () => {
    if (proposal?.canUndo === false || proposal?.meta?.undoable === false) return false;
    if (typeof canUndo === "function") return Boolean(canUndo(proposal));
    if (canUndo !== null && canUndo !== undefined) return Boolean(canUndo);
    return true;
  };

  function render() {
    const hadFocus =
      typeof document !== "undefined" &&
      document.activeElement &&
      card.contains?.(document.activeElement);

    clearUndoTimer();
    renderAbort?.abort();
    renderAbort = null;
    hovered = false;
    focused = false;
    delete card.dataset.paused;
    card.dataset.state = state;
    card.replaceChildren();

    /** @param {HTMLElement | null} [preferredEl=null] */
    const restoreCardFocus = (preferredEl = null) => {
      if (!hadFocus) return;
      const target = preferredEl || card;
      if (target === card && !card.getAttribute("tabindex")) {
        card.setAttribute("tabindex", "-1");
      }
      if (typeof target.focus === "function") {
        try {
          target.focus({ preventScroll: true });
        } catch {
          target.focus();
        }
      }
    };

    if (state === "building") {
      const head = document.createElement("div");
      head.className = "tb-proposal-head";
      const sp = document.createElement("progress");
      sp.className = "tb-spinner tb-spinner-sm";
      sp.setAttribute("aria-label", "Drafting proposal");
      const txt = document.createElement("span");
      txt.textContent = proposal?.title ? `Drafting: ${proposal.title}...` : "Drafting proposal…";
      head.append(sp, txt);
      card.append(head);
      return;
    }

    const head = document.createElement("div");
    head.className = "tb-proposal-head";

    const actionBadge = document.createElement("span");
    actionBadge.className =
      state === "applied"
        ? "badge badge-ok"
        : state === "failed"
          ? "badge badge-danger"
          : state === "dismissed" || state === "undone"
            ? "badge"
            : "badge badge-accent";
    const actionText = String(
      proposal?.actionLabel || proposal?.action || proposal?.action_type || proposal?.proposal_type || "Action",
    )
      .replace(/[_-]+/g, " ")
      .replace(/\b\w/g, (c) => c.toUpperCase());
    actionBadge.textContent = actionText;

    const titleEl = document.createElement("strong");
    titleEl.className = "tb-proposal-title";
    titleEl.textContent = String(proposal?.title || "Proposed Change");

    head.append(actionBadge, titleEl);
    card.append(head);

    if (proposal?.summary) {
      const summaryEl = document.createElement("p");
      summaryEl.className = "tb-proposal-summary";
      summaryEl.textContent = String(proposal.summary);
      card.append(summaryEl);
    }

    if (typeof renderPreview === "function") {
      const previewNode = renderPreview(proposal, state);
      if (previewNode) card.append(previewNode);
    }

    const isMemoryCard =
      String(proposal?.action || proposal?.action_type || proposal?.proposal_type || "")
        .trim()
        .toLowerCase() === "save_memory_card";
    /** @type {Record<string, any> | null} */
    let singleMemoryCard = null;
    if (isMemoryCard) {
      const memInfo = normalizeMemoryProposalPreview(proposal?.payload || {});
      if (memInfo.cards.length === 1) singleMemoryCard = memInfo.cards[0];
      if (memInfo.cards.length > 0) {
        const preview = document.createElement("div");
        preview.className = "tb-memory-proposal-preview";
        for (const item of memInfo.cards.slice(0, 5)) {
          const row = document.createElement("div");
          row.className = "tb-memory-proposal-item";
          const frontEl = document.createElement("div");
          frontEl.className = "tb-memory-proposal-front";
          frontEl.textContent = String(item.front || "");
          row.append(frontEl);
          if (item.back) {
            const backEl = document.createElement("div");
            backEl.className = "tb-memory-proposal-back";
            backEl.textContent = String(item.back);
            row.append(backEl);
          }
          if (item.hint) {
            const hintEl = document.createElement("div");
            hintEl.className = "tb-memory-proposal-hint";
            hintEl.textContent = `Hint: ${String(item.hint)}`;
            row.append(hintEl);
          }
          preview.append(row);
        }
        if (memInfo.cards.length > 5) {
          const more = document.createElement("div");
          more.className = "tb-memory-proposal-hint";
          more.textContent = `+${memInfo.cards.length - 5} more card${memInfo.cards.length - 5 === 1 ? "" : "s"}`;
          preview.append(more);
        }
        card.append(preview);
      }

      if (state === "ready" || state === "failed") {
        const initialDeck = String(
          /** @type {any} */ (proposal)._selectedDeck || memInfo.deck || "General",
        ).trim() || "General";
        /** @type {any} */ (proposal)._selectedDeck = initialDeck;

        const deckRow = document.createElement("div");
        deckRow.className = "tb-memory-deck-row";
        const deckLbl = document.createElement("span");
        deckLbl.className = "tb-memory-deck-label";
        deckLbl.textContent = "Deck";
        const deckSel = document.createElement("select");
        deckSel.className = "tb-select tb-memory-deck-select";
        deckSel.setAttribute("aria-label", "Target Memory deck");
        const initOpt = document.createElement("option");
        initOpt.value = initialDeck;
        initOpt.textContent = initialDeck;
        deckSel.append(initOpt);
        deckSel.value = initialDeck;
        deckSel.addEventListener("change", () => {
          /** @type {any} */ (proposal)._selectedDeck = deckSel.value;
        });
        deckRow.append(deckLbl, deckSel);
        card.append(deckRow);

        void getCachedMemoryDecks().then((names) => {
          if (!deckSel.isConnected) return;
          const current = deckSel.value || initialDeck;
          const merged = [current, ...names.filter((n) => n !== current)];
          deckSel.replaceChildren();
          for (const name of merged) {
            const opt = document.createElement("option");
            opt.value = name;
            opt.textContent = name;
            deckSel.append(opt);
          }
          deckSel.value = current;
        });
      }
    }

    if (state === "ready" || state === "applying" || state === "failed") {
      const actions = document.createElement("div");
      actions.className = "tb-proposal-actions";

      const applyBtn = document.createElement("button");
      applyBtn.type = "button";
      applyBtn.className = "btn btn-primary btn-sm btn-loadable";
      if (state === "applying") {
        applyBtn.dataset.loading = "true";
        applyBtn.setAttribute("aria-busy", "true");
        applyBtn.setAttribute("aria-disabled", "true");
      }
      const applyContent = document.createElement("span");
      applyContent.className = "btn-content";
      const applyLabel = document.createElement("span");
      applyLabel.textContent = state === "failed" ? "Retry Apply" : isMemoryCard ? "Save to Memory" : "Apply";
      applyContent.append(tbIcon(isMemoryCard ? "memory" : "check", "sm"), applyLabel);
      const sp = document.createElement("progress");
      sp.className = "tb-spinner tb-spinner-sm";
      sp.setAttribute("aria-label", "Applying");
      applyBtn.append(applyContent, sp);
      applyBtn.addEventListener("click", async () => {
        if (state === "applying") return;
        state = "applying";
        render();
        try {
          if (typeof onApply === "function") await onApply(proposal, card);
          state = "applied";
          undoRemaining = resolveRemainingUndoMs(proposal, effectiveUndoWindowMs);
          render();
        } catch {
          state = "failed";
          render();
        }
      });

      const dismissBtn = document.createElement("button");
      dismissBtn.type = "button";
      dismissBtn.className = "btn btn-ghost btn-sm";
      dismissBtn.disabled = state === "applying";
      const disSpan = document.createElement("span");
      disSpan.textContent = "Dismiss";
      dismissBtn.append(disSpan);
      dismissBtn.addEventListener("click", async () => {
        if (typeof onDismiss === "function") await onDismiss(proposal, card);
        state = "dismissed";
        render();
      });

      actions.append(applyBtn);
      if (isMemoryCard && singleMemoryCard && state !== "applying") {
        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = "btn btn-secondary btn-sm";
        const eSpan = document.createElement("span");
        eSpan.textContent = "Edit";
        editBtn.append(tbIcon("edit", "sm"), eSpan);
        editBtn.addEventListener("click", () => {
          const item = singleMemoryCard || {};
          const p = proposal?.payload || {};
          const targetDeck = String(
            /** @type {any} */ (proposal)._selectedDeck || item.deck || p.deck || "General",
          );
          void openRememberDialog({
            defaultDeck: targetDeck,
            cardType: item.card_type === "cloze" ? "cloze" : "basic",
            front: String(item.front || ""),
            back: String(item.back || ""),
            hint: String(item.hint || ""),
            notes: String(item.notes || ""),
            tags: Array.isArray(item.tags) ? item.tags : Array.isArray(p.tags) ? p.tags : [],
            ttsDialect: String(item.tts_dialect || p.tts_dialect || ""),
            audioFirst: Boolean(item.audio_first || p.audio_first),
            sourceLabel: String(p.source_label || ""),
            sourceUrl: String(p.source_url || ""),
            onSaved: async () => {
              if (typeof onDismiss === "function") {
                try {
                  await onDismiss(proposal, card);
                } catch {
                  // Card is already saved in Memory; ignore proposal dismiss failure
                }
              }
              undoRemaining = 0;
              state = "applied";
              render();
            },
          });
        });
        actions.append(editBtn);
      }
      actions.append(dismissBtn);
      card.append(actions);
      if (typeof decorateCard === "function") decorateCard(card, proposal, state);
      restoreCardFocus(applyBtn);
      return;
    }

    if (state === "applied") {
      const row = document.createElement("div");
      row.className = "tb-proposal-undo-bar";

      const okBadge = document.createElement("span");
      okBadge.className = "badge badge-ok";
      const okSpan = document.createElement("span");
      okSpan.textContent = "Applied";
      okBadge.append(tbIcon("check", "sm"), okSpan);
      row.append(okBadge);

      if (typeof onUndo === "function" && isUndoAllowed() && undoRemaining > 0) {
        const undoBtn = document.createElement("button");
        undoBtn.type = "button";
        undoBtn.className = "btn btn-ghost btn-sm";
        const uSpan = document.createElement("span");
        uSpan.textContent = "Undo";
        undoBtn.append(tbIcon("undo", "sm"), uSpan);

        const bar = document.createElement("div");
        bar.className = "tb-proposal-undo-timer";
        bar.setAttribute("aria-hidden", "true");
        card.style.setProperty("--undo-ms", `${undoRemaining}ms`);

        const pauseUndo = () => {
          if (state !== "applied" || undoTimerId === null) return;
          clearUndoTimer();
          const elapsed = nowMs() - undoStarted;
          undoRemaining = Math.max(250, undoRemaining - elapsed);
          card.dataset.paused = "true";
        };

        const scheduleExpire = () => {
          if (state !== "applied" || hovered || focused) return;
          clearUndoTimer();
          delete card.dataset.paused;
          undoStarted = nowMs();
          undoTimerId = window.setTimeout(() => {
            undoTimerId = null;
            renderAbort?.abort();
            renderAbort = null;
            undoBtn.remove();
            bar.remove();
          }, undoRemaining);
        };

        const canHover =
          typeof window === "undefined" ||
          typeof window.matchMedia !== "function" ||
          window.matchMedia("(hover: hover)").matches;

        renderAbort = typeof AbortController !== "undefined" ? new AbortController() : null;
        const listenerOpts = renderAbort ? { signal: renderAbort.signal } : undefined;

        if (canHover) {
          card.addEventListener(
            "mouseenter",
            () => {
              hovered = true;
              pauseUndo();
            },
            listenerOpts,
          );
          card.addEventListener(
            "mouseleave",
            () => {
              hovered = false;
              scheduleExpire();
            },
            listenerOpts,
          );
        }
        card.addEventListener(
          "focusin",
          () => {
            focused = true;
            pauseUndo();
          },
          listenerOpts,
        );
        card.addEventListener(
          "focusout",
          (e) => {
            const related = /** @type {Node | null} */ (/** @type {FocusEvent} */ (e)?.relatedTarget ?? null);
            if (!card.contains?.(related)) {
              focused = false;
              scheduleExpire();
            }
          },
          listenerOpts,
        );

        undoBtn.addEventListener("click", async () => {
          clearUndoTimer();
          undoBtn.disabled = true;
          try {
            await onUndo(proposal, card);
            state = "undone";
            render();
          } catch {
            undoBtn.disabled = false;
            scheduleExpire();
          }
        });

        row.append(undoBtn);
        card.append(row, bar);
        scheduleExpire();
        if (typeof decorateCard === "function") decorateCard(card, proposal, state);
        restoreCardFocus(undoBtn);
        return;
      }

      card.append(row);
      if (typeof decorateCard === "function") decorateCard(card, proposal, state);
      restoreCardFocus();
      return;
    }

    const doneRow = document.createElement("div");
    const statusBadge = document.createElement("span");
    statusBadge.className = "badge";
    statusBadge.textContent = state === "undone" ? "Undone" : "Dismissed";
    doneRow.append(statusBadge);
    card.append(doneRow);
    if (typeof decorateCard === "function") decorateCard(card, proposal, state);
    restoreCardFocus();
  }

  render();
  card.setProposalState = (nextState) => {
    state = String(nextState || "ready").toLowerCase();
    if (state === "pending") state = "ready";
    if (state === "applied") {
      undoRemaining = resolveRemainingUndoMs(proposal, effectiveUndoWindowMs);
    }
    render();
  };
  return card;
}

/**
 * Render a multi-proposal Apply All / Dismiss All batch bar.
 * @param {number} count
 * @param {ProposalBatchBarOptions} [options]
 * @returns {HTMLDivElement}
 */
export function renderProposalBatchBar(count, { onApplyAll = null, onDismissAll = null } = {}) {
  const bar = document.createElement("div");
  bar.className = "tb-proposal-batch";

  const label = document.createElement("span");
  label.className = "tb-proposal-batch-count";
  label.textContent = `${count} proposed changes ready`;

  const btns = document.createElement("div");
  btns.className = "tb-proposal-actions";

  const applyAll = document.createElement("button");
  applyAll.type = "button";
  applyAll.className = "btn btn-primary btn-sm";
  const aSpan = document.createElement("span");
  aSpan.textContent = "Apply All";
  applyAll.append(tbIcon("check", "sm"), aSpan);
  applyAll.addEventListener("click", () => onApplyAll?.());

  const dismissAll = document.createElement("button");
  dismissAll.type = "button";
  dismissAll.className = "btn btn-ghost btn-sm";
  const dSpan = document.createElement("span");
  dSpan.textContent = "Dismiss All";
  dismissAll.append(dSpan);
  dismissAll.addEventListener("click", () => onDismissAll?.());

  btns.append(applyAll, dismissAll);
  bar.append(label, btns);
  return bar;
}

/**
 * Convert pasted HTML <table> markup into clean GFM pipe-table markdown.
 * @param {string} html
 * @returns {string}
 */
export function htmlTableToMarkdown(html) {
  if (!html || !/<table\b/i.test(html)) return "";
  const doc = new DOMParser().parseFromString(html, "text/html");
  const table = doc.querySelector("table");
  if (!table) return "";

  /** @type {string[][]} */
  const rows = [];
  for (const tr of table.querySelectorAll("tr")) {
    const cells = Array.from(tr.querySelectorAll("th, td")).map((cell) =>
      String(cell.textContent || "")
        .replace(/\s+/g, " ")
        .replace(/\|/g, "\\|")
        .trim(),
    );
    if (cells.some((c) => c.length > 0)) {
      rows.push(cells);
    }
  }
  if (rows.length === 0) return "";

  const colCount = Math.max(...rows.map((r) => r.length));
  /** @param {string[]} r */
  const pad = (r) => {
    const out = r.slice();
    while (out.length < colCount) out.push("");
    return out;
  };
  const header = pad(rows[0]);
  const sep = Array.from({ length: colCount }, () => "---");
  const lines = [
    `| ${header.join(" | ")} |`,
    `| ${sep.join(" | ")} |`,
    ...rows.slice(1).map((r) => `| ${pad(r).join(" | ")} |`),
  ];
  return lines.join("\n");
}

/**
 * Initialize a chat composer textarea:
 * - field-sizing: content auto-grow fallback
 * - IME guard (e.isComposing || e.keyCode === 229) BEFORE e.preventDefault()
 * - text/html <table> inspected BEFORE image/* items on paste!
 *
 * @param {ChatComposerOptions} [options]
 * @returns {ChatComposerController}
 */
export function initChatComposer({
  textarea = null,
  form = null,
  onSubmit = null,
  onPasteFiles = null,
  onTablePaste = null,
} = {}) {
  if (!textarea) return { resize() {}, destroy() {} };

  const textareaEl = textarea;
  const nativeFieldSizing =
    typeof CSS !== "undefined" && typeof CSS.supports === "function" && CSS.supports("field-sizing", "content");

  const resize = () => {
    if (nativeFieldSizing) {
      if (textareaEl.style.height) textareaEl.style.height = "";
      return;
    }
    textareaEl.style.height = "auto";
    const maxPx = 220;
    textareaEl.style.height = `${Math.min(maxPx, Math.max(44, textareaEl.scrollHeight))}px`;
  };

  const onInput = rafThrottle(resize);

  /** @param {KeyboardEvent} e */
  const onKeyDown = (e) => {
    // Mandatory IME guard BEFORE preventDefault()
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter" && !e.shiftKey && !e.altKey) {
      e.preventDefault();
      if (typeof onSubmit === "function") {
        onSubmit(textareaEl.value);
      } else if (form) {
        form.requestSubmit();
      }
    }
  };

  /** @param {ClipboardEvent} e */
  const onPaste = (e) => {
    const cd = e.clipboardData;
    if (!cd) return;

    // 1. Inspect text/html <table> BEFORE image/* items (Excel/Sheets put both on clipboard!)
    const html = cd.getData("text/html");
    if (html && /<table\b/i.test(html)) {
      const md = htmlTableToMarkdown(html);
      if (md) {
        e.preventDefault();
        if (typeof onTablePaste === "function") {
          onTablePaste(md);
        } else {
          const start = textareaEl.selectionStart ?? textareaEl.value.length;
          const end = textareaEl.selectionEnd ?? start;
          const before = textareaEl.value.slice(0, start);
          const after = textareaEl.value.slice(end);
          textareaEl.value = `${before}${md}${after}`;
          const caret = start + md.length;
          textareaEl.setSelectionRange(caret, caret);
          textareaEl.dispatchEvent(new Event("input", { bubbles: true }));
        }
        return;
      }
    }

    // 2. Otherwise forward pasted image/file items
    if (typeof onPasteFiles === "function" && cd.items) {
      /** @type {File[]} */
      const files = [];
      for (const item of cd.items) {
        if (item.kind === "file") {
          const f = item.getAsFile();
          if (f) files.push(f);
        }
      }
      if (files.length > 0) {
        e.preventDefault();
        onPasteFiles(files);
      }
    }
  };

  /** @param {Event} e */
  const onFormSubmit = (e) => {
    if (typeof onSubmit === "function") {
      e.preventDefault();
      onSubmit(textareaEl.value);
    }
  };

  if (!nativeFieldSizing) {
    textareaEl.addEventListener("input", onInput);
  }
  textareaEl.addEventListener("keydown", onKeyDown);
  textareaEl.addEventListener("paste", onPaste);
  if (form) form.addEventListener("submit", onFormSubmit);

  resize();

  return {
    resize,
    destroy() {
      onInput.cancel();
      if (!nativeFieldSizing) {
        textareaEl.removeEventListener("input", onInput);
      }
      textareaEl.removeEventListener("keydown", onKeyDown);
      textareaEl.removeEventListener("paste", onPaste);
      if (form) form.removeEventListener("submit", onFormSubmit);
    },
  };
}

/**
 * Passive wheel/touchmove auto-scroll controller for streaming chat feeds.
 * Yields auto-scroll immediately when the user scrolls up, resumes near bottom.
 *
 * @param {HTMLElement | null | undefined} scrollEl
 * @param {{ bottomThresholdPx?: number }} [options]
 * @returns {ChatAutoScrollController}
 */
export function initChatAutoScroll(scrollEl, { bottomThresholdPx = 36 } = {}) {
  if (!scrollEl) {
    return { scrollToBottom() {}, isFollowing: () => false, reset() {}, destroy() {} };
  }

  const scroller = scrollEl;
  let following = true;
  /** @type {number | null} */
  let lastTouchY = null;

  const isNearBottom = () =>
    scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight <= bottomThresholdPx;

  const flushScroll = rafThrottle(() => {
    if (!following) return;
    scroller.scrollTop = scroller.scrollHeight;
  });

  /** @param {WheelEvent} e */
  const onWheel = (e) => {
    if (e.deltaY < 0) following = false;
  };
  /** @param {TouchEvent} e */
  const onTouchStart = (e) => {
    lastTouchY = e.touches?.[0]?.clientY ?? null;
  };
  /** @param {TouchEvent} e */
  const onTouchMove = (e) => {
    const y = e.touches?.[0]?.clientY;
    if (typeof y === "number" && typeof lastTouchY === "number") {
      // Finger dragging downward scrolls content upward -> yield auto-scroll without forcing layout read
      if (y - lastTouchY > 4) following = false;
      lastTouchY = y;
    } else if (!isNearBottom()) {
      following = false;
    }
  };
  const onTouchEnd = () => {
    lastTouchY = null;
  };
  const onScroll = () => {
    if (isNearBottom()) following = true;
  };

  scroller.addEventListener("wheel", onWheel, { passive: true });
  scroller.addEventListener("touchstart", onTouchStart, { passive: true });
  scroller.addEventListener("touchmove", onTouchMove, { passive: true });
  scroller.addEventListener("touchend", onTouchEnd, { passive: true });
  scroller.addEventListener("scroll", onScroll, { passive: true });

  return {
    scrollToBottom(force = false) {
      if (force) following = true;
      if (!following) return;
      flushScroll();
    },
    isFollowing: () => following,
    reset() {
      following = true;
      flushScroll.cancel();
      scroller.scrollTop = scroller.scrollHeight;
    },
    destroy() {
      flushScroll.cancel();
      scroller.removeEventListener("wheel", onWheel);
      scroller.removeEventListener("touchstart", onTouchStart);
      scroller.removeEventListener("touchmove", onTouchMove);
      scroller.removeEventListener("touchend", onTouchEnd);
      scroller.removeEventListener("scroll", onScroll);
    },
  };
}

/**
 * Render live activity row (.chat-live-activity) with native spinner and tabular-nums elapsed seconds.
 *
 * @param {HTMLElement | null | undefined} container
 * @param {LiveActivityOptions} [options]
 * @returns {LiveActivityHandle}
 */
export function renderLiveActivity(container, { text = "", startedAt = 0, active = false } = {}) {
  if (!container) return { stop() {} };
  const host = /** @type {HTMLElement & { _tbActivityInterval?: number | null }} */ (container);
  if (host._tbActivityInterval) {
    window.clearInterval(host._tbActivityInterval);
    host._tbActivityInterval = null;
  }

  if (!active) {
    host.hidden = true;
    host.replaceChildren();
    return { stop() {} };
  }

  host.hidden = false;
  host.className = "chat-live-activity";

  const spinner = document.createElement("progress");
  spinner.className = "tb-spinner tb-spinner-sm";
  spinner.setAttribute("aria-label", "Working");

  const label = document.createElement("span");
  label.textContent = String(text || "Thinking...");

  const elapsed = document.createElement("span");
  elapsed.className = "chat-live-elapsed num";

  const startMs = startedAt || nowMs();
  const updateElapsed = () => {
    const secs = Math.max(0, (nowMs() - startMs) / 1000);
    elapsed.textContent = `${secs.toFixed(1)}s`;
  };
  updateElapsed();

  host.replaceChildren(spinner, label, elapsed);
  host._tbActivityInterval = window.setInterval(updateElapsed, 200);

  return {
    stop() {
      if (host._tbActivityInterval) {
        window.clearInterval(host._tbActivityInterval);
        host._tbActivityInterval = null;
      }
    },
  };
}

/**
 * Map raw backend model IDs to calm, semantic tier labels so internal codenames
 * never appear in user-facing UI badges or pills.
 *
 * @param {string | null | undefined} rawModel
 * @returns {string}
 */
export function formatModelLabel(rawModel) {
  const clean = String(rawModel || "").trim();
  if (!clean) return "";
  const lower = clean.toLowerCase();

  if (lower === "auto") return "Auto";
  if (lower === "fast") return "Fast";
  if (lower === "balanced") return "Balanced";
  if (lower === "deep") return "Deep";
  if (lower === "extra deep" || lower === "extra-deep" || lower === "extra_deep") {
    return "Extra Deep";
  }

  if (
    lower.includes("carbon") ||
    lower.includes("ultra") ||
    lower.includes("xhigh") ||
    lower.includes("extra") ||
    (lower.includes("neon") && (lower.includes("high") || lower.includes("max")))
  ) {
    return "Extra Deep";
  }

  if (lower.includes("neon") || /\bpro\b/.test(lower) || lower.includes("-pro")) {
    return "Deep";
  }

  if (lower.includes("helium")) {
    if (lower.includes("medium") || lower.includes("high")) {
      return "Balanced";
    }
    return "Fast";
  }

  if (lower.includes("hydrogen")) {
    return "Balanced";
  }

  if (lower.includes("flash-lite") || lower.includes("lite")) {
    return "Fast";
  }

  if (lower.includes("flash")) {
    return lower.includes("high") ? "Balanced" : "Fast";
  }

  return clean;
}

/**
 * Render Copy / Retry / Model pill action bar on finalized assistant turns.
 *
 * @param {RenderTurnFooterOptions} [options]
 * @returns {HTMLDivElement}
 */
export function renderTurnFooter({ text = "", model = "", onCopy = null, onRetry = null } = {}) {
  const bar = document.createElement("div");
  bar.className = "chat-msg-actions";

  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "btn btn-ghost btn-sm";
  /** @param {boolean} copied */
  const setCopyVisual = (copied) => {
    const span = document.createElement("span");
    span.textContent = copied ? "Copied" : "Copy";
    copyBtn.replaceChildren(tbIcon(copied ? "check" : "copy", "sm"), span);
  };
  setCopyVisual(false);
  copyBtn.addEventListener("click", async () => {
    if (typeof onCopy === "function") await onCopy(text);
    else await copyText(text);
    setCopyVisual(true);
    window.setTimeout(() => setCopyVisual(false), 1600);
  });
  bar.append(copyBtn);

  if (typeof onRetry === "function") {
    const retryBtn = document.createElement("button");
    retryBtn.type = "button";
    retryBtn.className = "btn btn-ghost btn-sm tb-turn-retry-btn";
    retryBtn.dataset.tbRetryBtn = "true";
    const rSpan = document.createElement("span");
    rSpan.textContent = "Retry";
    retryBtn.append(tbIcon("retry", "sm"), rSpan);
    retryBtn.addEventListener("click", () => onRetry());
    bar.append(retryBtn);
  }

  const modelLabel = formatModelLabel(model);
  if (modelLabel) {
    const pill = document.createElement("span");
    pill.className = "chat-model-pill";
    pill.textContent = modelLabel;
    bar.append(pill);
  }

  return bar;
}

/**
 * Parse a Server-Sent Events (SSE) ``Response`` stream and invoke ``onEvent(type, payload)``
 * for each complete frame. Supports CRLF, multi-line ``data:`` blocks, comment keep-alives,
 * EOF flush, and optional ``AbortSignal`` cancellation.
 *
 * @param {Response | null | undefined} response
 * @param {SSEEventHandler} onEvent
 * @param {{ signal?: AbortSignal | null }} [options]
 * @returns {Promise<void>}
 */
export async function readSSEStream(response, onEvent, { signal = null } = {}) {
  const reader = response?.body?.getReader?.();
  if (!reader) return;
  const decoder = new TextDecoder();
  let buffer = "";
  let eventName = "";
  /** @type {string[]} */
  let dataLines = [];

  const dispatch = () => {
    if (!dataLines.length) {
      eventName = "";
      return;
    }
    const raw = dataLines.join("\n");
    dataLines = [];
    const typeHint = eventName;
    eventName = "";
    try {
      const parsed = JSON.parse(raw);
      const evType = (parsed && typeof parsed === "object" && parsed.type) || typeHint || "message";
      onEvent(String(evType), parsed && typeof parsed === "object" ? parsed : { value: parsed });
    } catch {
      onEvent(typeHint || "message", { text: raw });
    }
  };

  const onAbort = () => {
    reader.cancel().catch(() => {});
  };
  if (signal) {
    if (signal.aborted) {
      await reader.cancel().catch(() => {});
      try {
        reader.releaseLock();
      } catch {
        // ignore if already released
      }
      return;
    }
    signal.addEventListener("abort", onAbort, { once: true });
  }

  try {
    while (true) {
      if (signal?.aborted) {
        await reader.cancel().catch(() => {});
        break;
      }
      const { value, done } = await reader.read();
      if (done || signal?.aborted) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split(/\r?\n/);
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        if (line === "") {
          dispatch();
        } else if (line.startsWith(":")) {
          // SSE comment / keep-alive
        } else if (line.startsWith("event:")) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trimStart());
        }
      }
    }
    if (!signal?.aborted) {
      const tail = buffer + decoder.decode();
      if (tail) {
        for (const line of tail.split(/\r?\n/)) {
          if (line === "") dispatch();
          else if (line.startsWith("event:")) eventName = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
        }
      }
      dispatch();
    }
  } finally {
    if (signal) {
      signal.removeEventListener("abort", onAbort);
    }
    try {
      reader.releaseLock();
    } catch {
      // ignore if already released
    }
  }
}

/**
 * @param {ProposalEnvelope | null | undefined} prop
 * @returns {boolean}
 */
function isProposalPending(prop) {
  const st = String(prop?.status || prop?.state || "pending").toLowerCase();
  return st === "pending" || st === "ready";
}

/**
 * @param {ToolTraceStep} step
 * @returns {string}
 */
function defaultFormatToolStep(step) {
  const lbl = String(step?.label || step?.summary || step?.tool || "Tool step");
  const rawDetail = String(step?.detail || "").replace(/\s+/g, " ").trim();
  const detail = rawDetail && !lbl.includes(rawDetail) ? `: ${rawDetail}` : "";
  const dur =
    step?.duration !== undefined && step?.duration !== null && step?.duration !== ""
      ? ` (${step.duration}s)`
      : String(step?.state || "").toUpperCase() === "DONE"
        ? " (done)"
        : "";
  return `${lbl}${detail}${dur}`;
}

/**
 * @param {ToolTraceStep[]} steps
 * @param {boolean} live
 * @returns {string}
 */
function defaultFormatToolSummary(steps, live) {
  const n = steps.length;
  if (live) return `Working (${n} step${n === 1 ? "" : "s"})`;
  return `Analysis steps (${n})`;
}

/**
 * Reusable AI Advisor chat, SSE streaming, thread switcher, and proposal lifecycle controller.
 * Wires composer, auto-scroll, zero-leak streaming sanitizer, collapsible tool traces,
 * inline or external live activity row, proposal cards + in-place batch apply/dismiss bar +
 * 10s undo, graceful server-first stop, and retry/context hooks.
 *
 * @param {AdvisorControllerOptions} [options]
 * @returns {AdvisorController}
 */
export function createAdvisorController({
  messagesEl = null,
  formEl = null,
  inputEl = null,
  sendBtn = null,
  stopBtn = null,
  activityEl = null,
  statusEl = null,
  threadSelectEl = null,
  threadBarEl = null,
  newThreadBtn = null,
  deleteThreadBtn = null,
  starterPromptsEl = null,
  contextSubtitleEl = null,
  drawerCtrl = null,
  fenceTag = "",
  useThreads = false,
  defaultThreadTitle = "AI Advisor",
  hideThreadBarWhenSingle = true,
  reloadThreadOnDone = false,
  cancelGraceMs = 1500,
  undoWindowMs = 10000,
  streamUrl = "/api/advisor/stream",
  cancelUrl = "/api/advisor/cancel",
  applyProposalUrl = "/api/advisor/proposals/apply",
  batchApplyUrl = "/api/advisor/proposals/batch-apply",
  dismissUrl = "/api/advisor/proposals/dismiss",
  undoProposalUrl = "/api/advisor/proposals/undo",
  threadsUrl = "/api/advisor/threads",
  getThreadsUrl = null,
  getThreadMessagesUrl = null,
  getCreateThreadBody = null,
  formatThreadOption = null,
  confirmDeleteThread = null,
  onThreadsChanged = null,
  getRequestBody = null,
  getCancelBody = null,
  getHeaders = null,
  starterPrompts = null,
  renderEmptyState = null,
  quickPromptSelector = "",
  quickPromptRoot = null,
  onContextRefresh = null,
  renderMarkdownFn = renderMarkdown,
  renderUserBubble = null,
  decorateTurnFooter = null,
  formatToolStep = null,
  formatToolSummary = null,
  formatProposal = null,
  renderProposalPreview = null,
  decorateProposalCard = null,
  canUndoProposal = null,
  getApplyBody = null,
  getDismissBody = null,
  getBatchApplyBody = null,
  onProposalApplied = null,
  onProposalUndone = null,
  notify = showToast,
  onDataChanged = null,
  onEvent = null,
  onPasteFiles = null,
  onTablePaste = null,
  onUnauthorized = null,
  fetchImpl = null,
} = {}) {
  /** @type {(url: string, opts?: RequestInit) => Promise<Response>} */
  const doFetch = fetchImpl || ((url, opts) => fetch(url, opts));
  let streaming = false;
  /** @type {AbortController | null} */
  let activeAbort = null;
  /** @type {number | null} */
  let cancelAbortTimer = null;
  /** @type {LiveActivityHandle | null} */
  let activeActivityCtrl = null;
  /** @type {HTMLElement | null} */
  let inlineActivityEl = null;
  let activeStartedAt = 0;
  let activeThreadId = "";
  /** @type {AdvisorThread[]} */
  let threads = [];
  /** @type {AdvisorMessage[]} */
  let messages = [];
  let loaded = false;
  /** @type {Promise<AdvisorThread[] | void> | null} */
  let loadInFlight = null;
  /** @type {Record<string, any> | null} */
  let pendingExtraCtx = null;

  const autoScroll = initChatAutoScroll(messagesEl);
  const composerCtrl = inputEl
    ? initChatComposer({
        textarea: inputEl,
        form: formEl,
        onSubmit: (val) => {
          const extra = pendingExtraCtx || {};
          pendingExtraCtx = null;
          return send(val, extra);
        },
        onPasteFiles,
        onTablePaste,
      })
    : { resize() {}, destroy() {} };

  /**
   * @param {string} kind
   * @param {Record<string, string>} [base]
   * @param {string} [message]
   * @param {Record<string, any>} [extraCtx]
   * @returns {Record<string, string>}
   */
  function buildHeaders(kind, base = {}, message = "", extraCtx = {}) {
    const custom =
      typeof getHeaders === "function"
        ? getHeaders({ threadId: activeThreadId, kind, message, extraCtx }) || {}
        : {};
    return { ...base, ...custom };
  }

  /**
   * @param {Response} resp
   * @returns {boolean}
   */
  function checkUnauthorized(resp) {
    if (resp.status === 401) {
      if (typeof onUnauthorized === "function") onUnauthorized(resp);
      return true;
    }
    return false;
  }

  /**
   * @param {string} url
   * @param {unknown} payload
   * @param {string} [kind="post"]
   * @returns {Promise<Record<string, any>>}
   */
  async function postJson(url, payload, kind = "post") {
    const resp = await doFetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: buildHeaders(kind, { "Content-Type": "application/json" }),
      body: JSON.stringify(payload ?? {}),
    });
    if (checkUnauthorized(resp)) {
      throw new Error("Sign in required (401).");
    }
    /** @type {Record<string, any>} */
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const detail = data?.detail || data?.message || `Request failed (${resp.status})`;
      throw new Error(detail);
    }
    return data;
  }

  /**
   * @param {string} text
   * @returns {void}
   */
  function setStatus(text) {
    if (statusEl) statusEl.textContent = String(text || "");
  }

  /**
   * @param {boolean} busy
   * @returns {void}
   */
  function setBusy(busy) {
    streaming = busy;
    if (sendBtn) sendBtn.disabled = busy;
    if (stopBtn) {
      stopBtn.hidden = !busy;
      stopBtn.disabled = false;
    }
  }

  /** @returns {void} */
  function clearCancelTimer() {
    if (cancelAbortTimer !== null) {
      window.clearTimeout(cancelAbortTimer);
      cancelAbortTimer = null;
    }
  }

  /** @returns {void} */
  function stopActivity() {
    activeActivityCtrl?.stop?.();
    activeActivityCtrl = null;
    if (activityEl) {
      activityEl.hidden = true;
      activityEl.replaceChildren();
    }
    if (inlineActivityEl) {
      inlineActivityEl.remove();
      inlineActivityEl = null;
    }
  }

  /**
   * @param {string} text
   * @param {number} startedAt
   * @returns {void}
   */
  function updateActivity(text, startedAt) {
    const label = String(text || "Thinking...");
    setStatus(label);
    const target = activityEl || inlineActivityEl;
    if (!target) return;
    activeActivityCtrl?.stop?.();
    activeActivityCtrl = renderLiveActivity(target, {
      text: label,
      startedAt,
      active: true,
    });
  }

  /**
   * @param {ToolTraceStep[]} steps
   * @param {{ open?: boolean, live?: boolean, existingEl?: HTMLDetailsElement | null }} [opts]
   * @returns {HTMLDetailsElement}
   */
  function renderToolTrace(steps, { open = false, live = false, existingEl = null } = {}) {
    const details = existingEl || /** @type {HTMLDetailsElement} */ (document.createElement("details"));
    details.className = "tb-tool-trace";
    if (!existingEl) {
      details.open = Boolean(open);
    }

    let summary = /** @type {HTMLElement | null} */ (
      existingEl ? details.children?.[0] || details.querySelector?.("summary") : null
    );
    if (!summary || summary.tagName !== "SUMMARY") {
      summary = document.createElement("summary");
      details.append(summary);
    }
    const summaryText =
      typeof formatToolSummary === "function"
        ? formatToolSummary(steps, live)
        : defaultFormatToolSummary(steps, live);
    summary.textContent = String(summaryText || "");

    let body = /** @type {HTMLElement | null} */ (
      existingEl ? details.children?.[1] || details.querySelector?.(".tb-tool-body") : null
    );
    if (!body || !String(body.className || "").includes("tb-tool-body")) {
      body = document.createElement("div");
      body.className = "tb-tool-body";
      details.append(body);
    }

    const rowNodes = steps.map((st) => {
      const row = document.createElement("div");
      row.textContent =
        typeof formatToolStep === "function"
          ? String(formatToolStep(st) || "")
          : defaultFormatToolStep(st);
      return row;
    });
    body.replaceChildren(...rowNodes);
    return details;
  }

  /**
   * Remove stale Retry buttons from earlier assistant turns so only the latest turn offers Retry.
   * @returns {void}
   */
  function prunePriorRetryButtons() {
    if (!messagesEl) return;
    const buttons = messagesEl.querySelectorAll?.(".tb-turn-retry-btn") || [];
    for (const btn of buttons) {
      btn.remove();
    }
  }

  /**
   * Clear empty-state placeholder before appending live messages.
   * @returns {void}
   */
  function clearEmptyState() {
    if (!messagesEl) return;
    const emptyNode = messagesEl.querySelector?.(".tb-advisor-empty-state");
    if (emptyNode) emptyNode.remove();
  }

  /**
   * Show app-provided empty state when a thread has no messages.
   * @returns {void}
   */
  function showEmptyStateIfNeeded() {
    if (!messagesEl || typeof renderEmptyState !== "function") return;
    const rendered = renderEmptyState();
    if (!rendered) return;
    const wrap = document.createElement("div");
    wrap.className = "tb-advisor-empty-state";
    if (typeof rendered === "string") {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = rendered;
      wrap.append(p);
    } else {
      wrap.append(rendered);
    }
    messagesEl.replaceChildren(wrap);
  }

  /**
   * @param {HTMLElement} proposalsEl
   * @param {ProposalEnvelope[]} [items=[]]
   * @param {string[]} [malformed=[]]
   * @param {string} [messageId=""]
   * @returns {void}
   */
  function renderProposalsBlock(proposalsEl, items = [], malformed = [], messageId = "") {
    proposalsEl.replaceChildren();
    const list = Array.isArray(items) ? items : [];
    const bad = Array.isArray(malformed) ? malformed : [];
    if (!list.length && !bad.length) return;

    /** @type {Array<{ raw: ProposalEnvelope, view: ProposalEnvelope, card: ProposalCardElement }>} */
    const cardEntries = [];
    /** @type {HTMLDivElement | null} */
    let batchBar = null;
    /** @type {HTMLElement | null} */
    let batchLabelEl = null;

    const syncBatchBar = () => {
      if (!batchBar) return;
      const pendingCount = cardEntries.filter((e) => isProposalPending(e.raw)).length;
      batchBar.hidden = pendingCount < 2;
      if (batchLabelEl && pendingCount >= 2) {
        batchLabelEl.textContent = `${pendingCount} proposed changes ready`;
      }
    };

    const initialPending = list.filter((p) => isProposalPending(p));
    if (initialPending.length >= 2) {
      batchBar = renderProposalBatchBar(initialPending.length, {
        onApplyAll: async () => {
          const currentEntries = cardEntries.filter((e) => isProposalPending(e.raw));
          if (!currentEntries.length) {
            syncBatchBar();
            return;
          }
          try {
            const pendingProps = currentEntries.map((e) => e.raw);
            const ids = pendingProps.map((p) => p.id).filter(/** @returns {x is string} */ (x) => Boolean(x));
            const url =
              typeof batchApplyUrl === "function" ? batchApplyUrl(pendingProps) : batchApplyUrl;
            const body =
              typeof getBatchApplyBody === "function"
                ? getBatchApplyBody(pendingProps, messageId)
                : { proposal_ids: ids, proposals: ids.length ? [] : pendingProps };
            const data = await postJson(url, body, "batch-apply");

            /** @type {Map<string, ProposalEnvelope>} */
            const appliedById = new Map();
            /** @type {Set<string>} */
            const failedIds = new Set();

            if (Array.isArray(data.applied)) {
              for (const item of data.applied) {
                if (item && typeof item === "object" && item.id) {
                  appliedById.set(String(item.id), item);
                }
              }
            }
            if (Array.isArray(data.results)) {
              for (const r of data.results) {
                if (r?.ok && r.proposal?.id) {
                  appliedById.set(String(r.proposal.id), r.proposal);
                } else if (r && !r.ok && r.proposal?.id) {
                  failedIds.add(String(r.proposal.id));
                }
              }
            }
            if (Array.isArray(data.failed)) {
              for (const f of data.failed) {
                const fid = typeof f === "string" ? f : f?.id || f?.proposal_id;
                if (fid) failedIds.add(String(fid));
              }
            }

            let appliedCount = 0;
            for (const entry of currentEntries) {
              const pid = entry.raw.id ? String(entry.raw.id) : "";
              const updated = pid ? appliedById.get(pid) : null;
              if (updated) {
                Object.assign(entry.raw, updated);
                Object.assign(entry.view, updated);
                if (!entry.raw.status) entry.raw.status = "applied";
                entry.card.setProposalState?.("applied");
                appliedCount += 1;
              } else if (pid && failedIds.has(pid)) {
                entry.raw.status = "failed";
                entry.view.status = "failed";
                entry.card.setProposalState?.("failed");
              } else if (!Array.isArray(data.applied) && !Array.isArray(data.results)) {
                entry.raw.status = "applied";
                entry.view.status = "applied";
                entry.card.setProposalState?.("applied");
                appliedCount += 1;
              }
            }

            syncBatchBar();

            let suppressed = false;
            if (typeof onProposalApplied === "function") {
              const res = await onProposalApplied(
                { action: "batch_apply", title: "Apply All", payload: { proposals: pendingProps } },
                data,
              );
              if (res === true) suppressed = true;
            }
            if (!suppressed) {
              const reportedCount =
                typeof data.applied === "number"
                  ? data.applied
                  : Number(data.applied_count ?? data.count ?? appliedCount);
              notify?.(
                failedIds.size > 0
                  ? `Applied ${reportedCount}, ${failedIds.size} failed`
                  : `Applied ${reportedCount} changes`,
                { tone: failedIds.size > 0 ? "warm" : "ok" },
              );
              if (typeof onDataChanged === "function") {
                await onDataChanged(data.refresh_hints || [], data);
              }
            }
          } catch (err) {
            const msg = /** @type {{ message?: string }} */ (err)?.message || "Batch apply failed";
            notify?.(msg, { tone: "danger" });
          }
        },
        onDismissAll: async () => {
          const currentEntries = cardEntries.filter((e) => isProposalPending(e.raw));
          if (!currentEntries.length) {
            syncBatchBar();
            return;
          }
          try {
            const ids = currentEntries
              .map((e) => e.raw.id)
              .filter(/** @returns {x is string} */ (x) => Boolean(x));
            if (ids.length) {
              const url = typeof dismissUrl === "function" ? dismissUrl(null) : dismissUrl;
              const body =
                typeof getDismissBody === "function"
                  ? getDismissBody(ids, messageId)
                  : { proposal_ids: ids };
              await postJson(url, body, "dismiss");
            }
            for (const entry of currentEntries) {
              entry.raw.status = "dismissed";
              entry.view.status = "dismissed";
              entry.card.setProposalState?.("dismissed");
            }
            syncBatchBar();
          } catch (err) {
            const msg = /** @type {{ message?: string }} */ (err)?.message || "Dismiss failed";
            notify?.(msg, { tone: "danger" });
          }
        },
      });
      batchLabelEl = /** @type {HTMLElement | null} */ (
        batchBar.querySelector?.(".tb-proposal-batch-count") || batchBar.children?.[0] || null
      );
      proposalsEl.append(batchBar);
    }

    for (const rawProp of list) {
      const formatted =
        typeof formatProposal === "function" ? formatProposal(rawProp) || rawProp : rawProp;
      const viewProp =
        formatted === rawProp
          ? rawProp
          : Object.assign({}, rawProp, formatted);

      const card = renderProposalCard(viewProp, {
        undoWindowMs,
        renderPreview: renderProposalPreview,
        decorateCard: decorateProposalCard,
        canUndo: canUndoProposal,
        onApply: async (p) => {
          try {
            const url = typeof applyProposalUrl === "function" ? applyProposalUrl(p) : applyProposalUrl;
            const baseBody =
              typeof getApplyBody === "function"
                ? getApplyBody(p, messageId)
                : p?.id
                  ? { proposal_id: p.id, proposal: p }
                  : { proposal: p };
            const selectedDeck = String(/** @type {any} */ (p)?._selectedDeck || "").trim();
            const body = selectedDeck
              ? {
                  ...baseBody,
                  payload_overrides: {
                    ...baseBody?.payload_overrides,
                    deck: selectedDeck,
                  },
                }
              : baseBody;
            const data = await postJson(url, body, "apply");
            if (data.proposal && typeof data.proposal === "object") {
              Object.assign(rawProp, data.proposal);
              Object.assign(viewProp, data.proposal);
            } else {
              rawProp.status = "applied";
              viewProp.status = "applied";
            }
            syncBatchBar();
            let suppressed = false;
            if (typeof onProposalApplied === "function") {
              const res = await onProposalApplied(rawProp, data);
              if (res === true) suppressed = true;
            }
            if (!suppressed) {
              notify?.(data.summary || data.note || "Applied", { tone: "ok" });
              if (typeof onDataChanged === "function") {
                await onDataChanged(data.refresh_hints || [], data);
              }
            }
            return data;
          } catch (err) {
            const msg = /** @type {{ message?: string }} */ (err)?.message || "Apply failed";
            notify?.(msg, { tone: "danger" });
            throw err;
          }
        },
        onDismiss: async (p) => {
          try {
            if (p?.id) {
              const url = typeof dismissUrl === "function" ? dismissUrl(p) : dismissUrl;
              const body =
                typeof getDismissBody === "function"
                  ? getDismissBody(p, messageId)
                  : { proposal_id: p.id };
              await postJson(url, body, "dismiss");
            }
            rawProp.status = "dismissed";
            viewProp.status = "dismissed";
            syncBatchBar();
          } catch (err) {
            const msg = /** @type {{ message?: string }} */ (err)?.message || "Dismiss failed";
            notify?.(msg, { tone: "danger" });
            throw err;
          }
        },
        onUndo: async (p) => {
          try {
            const url =
              typeof undoProposalUrl === "function" ? undoProposalUrl(p) : undoProposalUrl;
            const data = await postJson(
              url,
              p?.id ? { proposal_id: p.id, proposal: p } : { proposal: p },
              "undo",
            );
            if (data.proposal && typeof data.proposal === "object") {
              Object.assign(rawProp, data.proposal);
              Object.assign(viewProp, data.proposal);
            } else {
              rawProp.status = "undone";
              viewProp.status = "undone";
            }
            let suppressed = false;
            if (typeof onProposalUndone === "function") {
              const res = await onProposalUndone(rawProp, data);
              if (res === true) suppressed = true;
            }
            if (!suppressed) {
              notify?.(data.summary || "Reverted", { tone: "ok" });
              if (typeof onDataChanged === "function") {
                await onDataChanged(data.refresh_hints || [], data);
              }
            }
            return data;
          } catch (err) {
            const msg = /** @type {{ message?: string }} */ (err)?.message || "Undo failed";
            notify?.(msg, { tone: "danger" });
            throw err;
          }
        },
      });
      cardEntries.push({ raw: rawProp, view: viewProp, card });
      proposalsEl.append(card);
    }

    for (const rawBad of bad) {
      proposalsEl.append(renderProposalCard({ state: "malformed", malformedRaw: rawBad }));
    }
  }

  /**
   * @param {HTMLElement} bubble
   * @param {HTMLElement} bodyEl
   * @param {AdvisorMessage} msg
   * @param {string} retryText
   * @param {Record<string, any>} [retryExtraCtx]
   * @returns {void}
   */
  function attachTurnFooter(bubble, bodyEl, msg, retryText, retryExtraCtx = {}) {
    const cleanText = String(msg.content || "");
    const footerEl = renderTurnFooter({
      text: cleanText,
      model: String(msg.model || ""),
      onRetry: retryText
        ? () => {
            if (streaming) return;
            send(retryText, retryExtraCtx);
          }
        : null,
    });
    if (typeof decorateTurnFooter === "function") {
      decorateTurnFooter(footerEl, msg, bodyEl);
    }
    bubble.append(footerEl);
  }

  /**
   * @param {"user" | "assistant"} role
   * @param {string} content
   * @param {{
   *   proposals?: ProposalEnvelope[],
   *   malformed?: string[],
   *   steps?: ToolTraceStep[],
   *   model?: string,
   *   retryText?: string,
   *   messageId?: string,
   *   rawMessage?: AdvisorMessage | null,
   * }} [opts]
   * @returns {{ bubble: HTMLElement, bodyEl?: HTMLDivElement, proposalsEl?: HTMLDivElement } | null}
   */
  function appendMessageBubble(
    role,
    content,
    {
      proposals = [],
      malformed = [],
      steps = [],
      model = "",
      retryText = "",
      messageId = "",
      rawMessage = null,
    } = {},
  ) {
    if (!messagesEl) return null;
    if (role === "user") {
      const userMsg = rawMessage || { role: "user", content: String(content || "") };
      if (typeof renderUserBubble === "function") {
        const customBubble = renderUserBubble(userMsg);
        if (customBubble) {
          messagesEl.append(customBubble);
          return { bubble: customBubble };
        }
      }
      const bubble = document.createElement("div");
      bubble.className = "chat-msg chat-msg-user";
      bubble.textContent = String(content || "");
      messagesEl.append(bubble);
      return { bubble };
    }

    const bubble = document.createElement("div");
    bubble.className = "chat-msg chat-msg-assistant";

    if (Array.isArray(steps) && steps.length > 0) {
      bubble.append(renderToolTrace(steps, { open: false, live: false }));
    }

    const bodyEl = document.createElement("div");
    bodyEl.className = "chat-body";
    const rawStr = String(content || "");
    let cleanText = rawStr;
    /** @type {string[]} */
    let malformedBlocks = Array.isArray(malformed) ? [...malformed] : [];
    if (rawStr) {
      if (fenceTag) {
        const san = sanitizeStreamingProposals(rawStr, fenceTag, { isFinal: true });
        cleanText = san.text;
        if (san.malformedBlocks.length && !malformedBlocks.length) {
          malformedBlocks = san.malformedBlocks;
        }
      }
      if (cleanText) renderMarkdownFn(bodyEl, cleanText);
    }

    const proposalsEl = document.createElement("div");
    proposalsEl.className = "chat-proposals";
    if (proposals.length || malformedBlocks.length) {
      renderProposalsBlock(proposalsEl, proposals, malformedBlocks, messageId);
    }
    bubble.append(bodyEl, proposalsEl);

    if (cleanText || proposals.length || malformedBlocks.length) {
      /** @type {AdvisorMessage} */
      const msgObj = rawMessage
        ? { ...rawMessage, content: cleanText, model: model || rawMessage.model || "" }
        : { id: messageId, role: "assistant", content: cleanText, model, proposals, steps };
      attachTurnFooter(bubble, bodyEl, msgObj, retryText);
    }
    messagesEl.append(bubble);
    return { bubble, bodyEl, proposalsEl };
  }

  /**
   * @param {StarterPromptItem} item
   * @returns {{ label: string, prompt: string, extraCtx: Record<string, any> } | null}
   */
  function normalizeStarterItem(item) {
    if (typeof item === "string") {
      const s = item.trim();
      return s ? { label: s, prompt: s, extraCtx: {} } : null;
    }
    if (Array.isArray(item) && item.length >= 2) {
      const label = String(item[0] || "").trim();
      const prompt = String(item[1] || label).trim();
      return label ? { label, prompt, extraCtx: {} } : null;
    }
    if (item && typeof item === "object") {
      const obj = /** @type {{ label?: string, prompt?: string, extraCtx?: Record<string, any> }} */ (item);
      const label = String(obj.label ?? obj.prompt ?? "").trim();
      const prompt = String(obj.prompt ?? obj.label ?? "").trim();
      return label ? { label, prompt, extraCtx: obj.extraCtx || {} } : null;
    }
    return null;
  }

  function syncStarterPromptsVisibility() {
    if (!starterPromptsEl) return;
    const pinned = starterPromptsEl.dataset.promptsPinned === "true";
    const hasPrompts = starterPromptsEl.childElementCount > 0;
    starterPromptsEl.hidden = !hasPrompts || (messages.length > 0 && !pinned);
  }

  function renderStarterPrompts() {
    if (typeof onContextRefresh === "function") onContextRefresh();
    if (!streaming && messages.length === 0) showEmptyStateIfNeeded();
    if (!starterPromptsEl) return;
    if (starterPrompts == null && starterPromptsEl.childElementCount > 0) {
      // Preserve static HTML prompt chips when starterPrompts option is omitted
      for (const el of starterPromptsEl.querySelectorAll("[data-quick-prompt]")) {
        if (/** @type {HTMLElement} */ (el).dataset.tbPromptWired === "1") continue;
        /** @type {HTMLElement} */ (el).dataset.tbPromptWired = "1";
        el.addEventListener("click", () => {
          const text = String(el.getAttribute("data-quick-prompt") || "").trim();
          if (text) void send(text);
        });
      }
      syncStarterPromptsVisibility();
      return;
    }
    const prompts = typeof starterPrompts === "function" ? starterPrompts() : starterPrompts || [];
    starterPromptsEl.replaceChildren();
    for (const rawItem of prompts) {
      const item = normalizeStarterItem(rawItem);
      if (!item) continue;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "tb-chip";
      const sp = document.createElement("span");
      sp.textContent = item.label;
      btn.append(sp);
      btn.addEventListener("click", () => send(item.prompt, item.extraCtx));
      starterPromptsEl.append(btn);
    }
    syncStarterPromptsVisibility();
  }

  function syncThreadSelect() {
    if (threadSelectEl) {
      threadSelectEl.replaceChildren();
      for (const t of threads) {
        const opt = document.createElement("option");
        opt.value = t.id;
        opt.textContent =
          typeof formatThreadOption === "function"
            ? formatThreadOption(t)
            : t.title || defaultThreadTitle;
        threadSelectEl.append(opt);
      }
      if (activeThreadId) threadSelectEl.value = activeThreadId;
    }
    if (threadBarEl) {
      threadBarEl.hidden = hideThreadBarWhenSingle ? threads.length <= 1 : threads.length === 0;
    }
    if (deleteThreadBtn) deleteThreadBtn.hidden = threads.length <= 1;
    if (typeof onThreadsChanged === "function") onThreadsChanged([...threads], activeThreadId);
  }

  /**
   * @param {AdvisorThread | null | undefined} nextThread
   * @returns {void}
   */
  function upsertThreadMetadata(nextThread) {
    if (!nextThread?.id) return;
    const idx = threads.findIndex((t) => t.id === nextThread.id);
    if (idx >= 0) {
      threads[idx] = { ...threads[idx], ...nextThread };
    } else if (useThreads) {
      threads = [nextThread, ...threads];
    }
    syncThreadSelect();
  }

  /**
   * @param {string} threadId
   * @returns {Promise<void>}
   */
  async function selectThread(threadId) {
    if (!useThreads || !threadId) return;
    activeThreadId = String(threadId);
    syncThreadSelect();
    const url =
      typeof getThreadMessagesUrl === "function"
        ? getThreadMessagesUrl(activeThreadId)
        : `${threadsUrl}/${encodeURIComponent(activeThreadId)}/messages`;
    const resp = await doFetch(url, {
      credentials: "same-origin",
      cache: "no-store",
      headers: buildHeaders("messages"),
    });
    if (checkUnauthorized(resp) || !resp.ok) return;
    /** @type {Record<string, any>} */
    const data = await resp.json().catch(() => ({}));
    if (messagesEl) messagesEl.replaceChildren();
    /** @type {AdvisorMessage[]} */
    const rawMsgs = Array.isArray(data.messages)
      ? data.messages
      : Array.isArray(data.thread?.messages)
        ? data.thread.messages
        : [];
    /** @type {ProposalEnvelope[]} */
    const flatProposals = Array.isArray(data.proposals)
      ? data.proposals
      : Array.isArray(data.thread?.proposals)
        ? data.thread.proposals
        : [];
    /** @type {Map<string, ProposalEnvelope[]>} */
    const propsByMsg = new Map();
    for (const p of flatProposals) {
      if (p?.message_id) {
        const key = String(p.message_id);
        const arr = propsByMsg.get(key) || [];
        arr.push(p);
        propsByMsg.set(key, arr);
      }
    }

    messages = rawMsgs;
    syncStarterPromptsVisibility();

    if (!rawMsgs.length) {
      showEmptyStateIfNeeded();
      autoScroll.reset();
      return;
    }

    let lastAssistantIdx = -1;
    for (let i = rawMsgs.length - 1; i >= 0; i -= 1) {
      if (rawMsgs[i]?.role === "assistant") {
        lastAssistantIdx = i;
        break;
      }
    }

    let lastUserText = "";
    for (let idx = 0; idx < rawMsgs.length; idx += 1) {
      const m = rawMsgs[idx];
      if (m.role === "user") {
        lastUserText = String(m.content || "");
        appendMessageBubble("user", lastUserText, { rawMessage: m });
      } else {
        const msgProps =
          Array.isArray(m.proposals) && m.proposals.length
            ? m.proposals
            : m.id
              ? propsByMsg.get(String(m.id)) || []
              : [];
        const msgSteps = m.steps || m.tool_trace || m.tool_steps || [];
        appendMessageBubble("assistant", m.content || "", {
          proposals: msgProps,
          steps: msgSteps,
          model: m.model || "",
          retryText: idx === lastAssistantIdx ? lastUserText : "",
          messageId: m.id || "",
          rawMessage: m,
        });
      }
    }
    autoScroll.reset();
  }

  /** @returns {Promise<AdvisorThread[] | void>} */
  async function loadThreadsInternal() {
    if (!useThreads) return;
    const url = typeof getThreadsUrl === "function" ? getThreadsUrl() : threadsUrl;
    const resp = await doFetch(url, {
      credentials: "same-origin",
      cache: "no-store",
      headers: buildHeaders("threads"),
    });
    if (checkUnauthorized(resp) || !resp.ok) return;
    const data = await resp.json().catch(() => ({}));
    threads = Array.isArray(data)
      ? data
      : Array.isArray(data?.threads)
        ? data.threads
        : [];
    if (!threads.length) {
      const body =
        typeof getCreateThreadBody === "function"
          ? getCreateThreadBody()
          : { title: defaultThreadTitle };
      const created = await postJson(threadsUrl, body, "create-thread");
      const threadObj = /** @type {AdvisorThread | null} */ (
        created.thread || (created.id ? created : null)
      );
      if (threadObj) threads = [threadObj];
    }
    if (!activeThreadId || !threads.some((t) => t.id === activeThreadId)) {
      activeThreadId = threads[0]?.id || "";
    }
    loaded = true;
    syncThreadSelect();
    if (activeThreadId) await selectThread(activeThreadId);
    renderStarterPrompts();
    return threads;
  }

  /** @returns {Promise<AdvisorThread[] | void>} */
  function loadThreads() {
    if (!useThreads) return Promise.resolve();
    if (loadInFlight) return loadInFlight;
    loadInFlight = loadThreadsInternal().finally(() => {
      loadInFlight = null;
    });
    return loadInFlight;
  }

  /**
   * Deduplicated thread loader — safe to invoke from open/focus/boot handlers concurrently.
   * @param {{ force?: boolean }} [opts]
   * @returns {Promise<AdvisorThread[] | void>}
   */
  function ensureLoaded({ force = false } = {}) {
    if (!useThreads) return Promise.resolve();
    if (!force && loaded && activeThreadId && threads.length > 0) {
      return Promise.resolve(threads);
    }
    return loadThreads();
  }

  /** @returns {Promise<AdvisorThread | null>} */
  async function createThread() {
    if (!useThreads) return null;
    const body =
      typeof getCreateThreadBody === "function"
        ? getCreateThreadBody()
        : { title: defaultThreadTitle };
    const created = await postJson(threadsUrl, body, "create-thread");
    const threadObj = /** @type {AdvisorThread | null} */ (
      created.thread || (created.id ? created : null)
    );
    if (threadObj) {
      threads = [threadObj, ...threads];
      activeThreadId = threadObj.id;
      messages = [];
      loaded = true;
      syncThreadSelect();
      if (messagesEl) messagesEl.replaceChildren();
      showEmptyStateIfNeeded();
      renderStarterPrompts();
      return threadObj;
    }
    return null;
  }

  /**
   * @param {string} [threadId=activeThreadId]
   * @returns {Promise<void>}
   */
  async function deleteThread(threadId = activeThreadId) {
    if (!useThreads || !threadId) return;
    const target = threads.find((t) => t.id === threadId) || { id: threadId };
    if (typeof confirmDeleteThread === "function") {
      const confirmed = await confirmDeleteThread(target);
      if (!confirmed) return;
    }
    const resp = await doFetch(`${threadsUrl}/${encodeURIComponent(threadId)}`, {
      method: "DELETE",
      credentials: "same-origin",
      headers: buildHeaders("delete-thread"),
    });
    if (checkUnauthorized(resp) || !resp.ok) return;
    threads = threads.filter((t) => t.id !== threadId);
    if (!threads.length) {
      activeThreadId = "";
      await loadThreads();
    } else {
      await selectThread(threads[0].id);
    }
  }

  /** @returns {Promise<void>} */
  async function stop() {
    if (stopBtn) stopBtn.disabled = true;
    if (streaming) {
      updateActivity("Stopping...", activeStartedAt || nowMs());
    }

    const abortRef = activeAbort;
    const grace = Math.max(0, Number(cancelGraceMs) || 0);
    if (abortRef) {
      clearCancelTimer();
      cancelAbortTimer = window.setTimeout(() => {
        cancelAbortTimer = null;
        if (activeAbort === abortRef) {
          abortRef.abort();
        }
      }, grace);
    }

    const payload =
      typeof getCancelBody === "function"
        ? getCancelBody({ threadId: activeThreadId })
        : activeThreadId
          ? { thread_id: activeThreadId }
          : {};
    const resolvedCancelUrl =
      typeof cancelUrl === "function" ? cancelUrl({ threadId: activeThreadId }) : cancelUrl;
    await doFetch(resolvedCancelUrl, {
      method: "POST",
      credentials: "same-origin",
      headers: buildHeaders("cancel", { "Content-Type": "application/json" }),
      body: JSON.stringify(payload),
    }).catch(() => {});
  }

  /**
   * @param {string} [rawMessage]
   * @param {Record<string, any>} [extraCtx={}]
   * @returns {Promise<void>}
   */
  async function send(rawMessage, extraCtx = {}) {
    if (streaming) return;
    const msg = String(rawMessage ?? inputEl?.value ?? "").trim();
    if (!msg) return;
    const resolvedExtraCtx = extraCtx && typeof extraCtx === "object" ? { ...extraCtx } : {};
    pendingExtraCtx = null;

    if (inputEl) {
      inputEl.value = "";
      composerCtrl.resize();
    }

    clearEmptyState();
    prunePriorRetryButtons();

    /** @type {AdvisorMessage} */
    const userMsgRecord = { role: "user", content: msg };
    messages.push(userMsgRecord);
    syncStarterPromptsVisibility();
    appendMessageBubble("user", msg, { rawMessage: userMsgRecord });

    const turn = appendMessageBubble("assistant", "");
    const { bubble, bodyEl, proposalsEl } = turn || {};
    autoScroll.scrollToBottom(true);

    const startedAt = nowMs();
    activeStartedAt = startedAt;
    activeAbort = typeof AbortController !== "undefined" ? new AbortController() : null;
    setBusy(true);

    if (!activityEl && bubble) {
      inlineActivityEl = document.createElement("div");
      inlineActivityEl.className = "chat-live-activity";
      insertBeforeSafe(bubble, inlineActivityEl, bodyEl || null);
    }
    updateActivity("Thinking...", startedAt);

    let fullText = "";
    let proposalsRendered = false;
    let hasProse = false;
    let finalized = false;
    let userToggledTrace = false;
    /** @type {ToolTraceStep[]} */
    const liveSteps = [];
    /** @type {HTMLDetailsElement | null} */
    let traceEl = null;
    /** @type {{ building: boolean, count: number, titles: string[] }} */
    let wireProposalState = { building: false, count: 0, titles: [] };

    const clearPendingPlaceholder = () => {
      wireProposalState = { building: false, count: 0, titles: [] };
      if (proposalsEl) {
        syncPendingProposalPlaceholder(proposalsEl, { buildingProposal: false });
      }
    };

    const syncPlaceholderFromState = () => {
      if (!proposalsEl) return;
      const san = fenceTag
        ? sanitizeStreamingProposals(fullText, fenceTag, { isFinal: false })
        : { text: fullText, buildingProposal: false, pendingCount: 0, titles: [], malformedBlocks: [] };
      const isBuildingProposal =
        wireProposalState.building || san.buildingProposal || san.pendingCount > 0;
      const pendingCount = Math.max(
        wireProposalState.count || 0,
        san.pendingCount || 0,
        isBuildingProposal ? 1 : 0,
      );
      const mergedTitles =
        wireProposalState.titles.length > 0 ? wireProposalState.titles : san.titles;
      syncPendingProposalPlaceholder(proposalsEl, {
        buildingProposal: isBuildingProposal,
        pendingCount,
        titles: mergedTitles,
      });
    };

    /** @param {ToolTraceStep} stepObj */
    const recordLiveStep = (stepObj) => {
      if (!stepObj || typeof stepObj !== "object") return;
      if (stepObj.index !== undefined && stepObj.index !== null) {
        const idxPos = liveSteps.findIndex((s) => String(s.index) === String(stepObj.index));
        if (idxPos >= 0) liveSteps[idxPos] = { ...liveSteps[idxPos], ...stepObj };
        else liveSteps.push(stepObj);
      } else {
        liveSteps.push(stepObj);
      }

      if (bubble) {
        if (!traceEl) {
          traceEl = renderToolTrace(liveSteps, { open: !hasProse, live: true });
          const summaryEl = traceEl.children?.[0] || traceEl.querySelector?.("summary");
          summaryEl?.addEventListener?.("click", () => {
            userToggledTrace = true;
          });
          insertBeforeSafe(bubble, traceEl, bodyEl || null);
        } else {
          renderToolTrace(liveSteps, { open: !hasProse, live: true, existingEl: traceEl });
          if (!userToggledTrace) {
            traceEl.open = !hasProse;
          }
        }
      }

      const stepLabel =
        typeof formatToolStep === "function"
          ? formatToolStep(stepObj)
          : String(stepObj.label || stepObj.summary || stepObj.tool || "Working...");
      if (stepLabel) updateActivity(stepLabel, startedAt);
      autoScroll.scrollToBottom();
    };

    const finalizeToolTrace = () => {
      if (!traceEl || !liveSteps.length) return;
      renderToolTrace(liveSteps, { open: false, live: false, existingEl: traceEl });
      if (!userToggledTrace) {
        traceEl.open = false;
      }
    };

    const flushStreamRender = rafThrottle(() => {
      if (!bodyEl) return;
      if (fenceTag) {
        const san = sanitizeStreamingProposals(fullText, fenceTag, { isFinal: false });
        if (san.text.trim().length > 0 && !hasProse) {
          hasProse = true;
          if (traceEl && !userToggledTrace) traceEl.open = false;
        }
        renderMarkdownFn(bodyEl, san.text);
        if (proposalsEl) {
          const isBuildingProposal =
            wireProposalState.building || san.buildingProposal || san.pendingCount > 0;
          const pendingCount = Math.max(
            wireProposalState.count || 0,
            san.pendingCount || 0,
            isBuildingProposal ? 1 : 0,
          );
          const mergedTitles =
            wireProposalState.titles.length > 0 ? wireProposalState.titles : san.titles;
          syncPendingProposalPlaceholder(proposalsEl, {
            buildingProposal: isBuildingProposal,
            pendingCount,
            titles: mergedTitles,
          });
        }
      } else {
        if (fullText.trim().length > 0 && !hasProse) {
          hasProse = true;
          if (traceEl && !userToggledTrace) traceEl.open = false;
        }
        renderMarkdownFn(bodyEl, fullText);
        if (proposalsEl && wireProposalState.building) {
          syncPlaceholderFromState();
        }
      }
      autoScroll.scrollToBottom();
    });

    /**
     * @param {Record<string, any>} [ev]
     * @returns {void}
     */
    const renderCancelledTurn = (ev = {}) => {
      if (finalized) return;
      finalized = true;
      flushStreamRender.cancel();
      clearPendingPlaceholder();
      finalizeToolTrace();
      const rawPartial = ev.clean_text ?? ev.content ?? fullText;
      const partialTxt = fenceTag
        ? sanitizeStreamingProposals(String(rawPartial || ""), fenceTag, { isFinal: true }).text
        : String(rawPartial || "");
      if (bodyEl) {
        if (partialTxt) renderMarkdownFn(bodyEl, partialTxt);
        else bodyEl.textContent = String(ev.message || "Stopped.");
      }
      setStatus("Stopped");
      if (bubble && bodyEl) {
        attachTurnFooter(
          bubble,
          bodyEl,
          { role: "assistant", content: partialTxt, steps: [...liveSteps] },
          msg,
          resolvedExtraCtx,
        );
      }
      autoScroll.scrollToBottom();
    };

    try {
      const reqCtx = { message: msg, threadId: activeThreadId, extraCtx: resolvedExtraCtx };
      const payload =
        typeof getRequestBody === "function"
          ? getRequestBody(reqCtx)
          : activeThreadId
            ? { message: msg, thread_id: activeThreadId }
            : { message: msg };

      const resolvedStreamUrl =
        typeof streamUrl === "function" ? streamUrl(reqCtx) : streamUrl;

      const resp = await doFetch(resolvedStreamUrl, {
        method: "POST",
        credentials: "same-origin",
        headers: buildHeaders("stream", { "Content-Type": "application/json" }, msg, resolvedExtraCtx),
        body: JSON.stringify(payload),
        signal: activeAbort?.signal,
      });

      if (checkUnauthorized(resp)) {
        if (typeof onUnauthorized !== "function") {
          const detail = "Sign in required.";
          if (bodyEl) bodyEl.textContent = detail;
          notify?.(detail, { tone: "danger" });
        }
        return;
      }

      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        const detail = errData?.detail || errData?.message || "Advisor request failed.";
        if (bodyEl) bodyEl.textContent = detail;
        setStatus("Error");
        notify?.(detail, { tone: "danger" });
        if (bubble && bodyEl) {
          attachTurnFooter(
            bubble,
            bodyEl,
            { role: "assistant", content: detail },
            msg,
            resolvedExtraCtx,
          );
        }
        return;
      }

      let shouldReloadAfterDone = false;

      await readSSEStream(
        resp,
        (evType, ev) => {
          if (evType === "meta" || evType === "init" || evType === "thread") {
            if (ev.thread?.id) {
              activeThreadId = String(ev.thread.id);
              upsertThreadMetadata(ev.thread);
            }
          } else if (evType === "status") {
            if (ev.status === "cancelled") {
              renderCancelledTurn(ev);
            } else if (ev.message) {
              updateActivity(String(ev.message), startedAt);
            }
          } else if (evType === "cancelled") {
            renderCancelledTurn(ev);
          } else if (
            evType === "tool_start" ||
            evType === "tool_end" ||
            evType === "tool_step" ||
            evType === "step"
          ) {
            const rawStep =
              ev.step && typeof ev.step === "object"
                ? { ...ev.step }
                : { ...ev };
            if (evType === "tool_start" && !rawStep.state) rawStep.state = "RUNNING";
            if (evType === "tool_end" && !rawStep.state) rawStep.state = "DONE";
            recordLiveStep(rawStep);
          } else if (evType === "text_delta" || evType === "delta" || evType === "text") {
            if (typeof ev.text === "string") {
              fullText += ev.text;
            } else if (typeof ev.delta === "string") {
              fullText += ev.delta;
            } else if (typeof ev.content === "string") {
              fullText = ev.content;
            }
            flushStreamRender();
          } else if (evType === "proposal_building") {
            const countNum =
              ev.count !== undefined && ev.count !== null ? Number(ev.count) : undefined;
            if (ev.building === false || (countNum !== undefined && countNum <= 0)) {
              wireProposalState = { building: false, count: 0, titles: [] };
            } else {
              const titles = Array.isArray(ev.titles) ? ev.titles.map(String).filter(Boolean) : [];
              wireProposalState = {
                building: true,
                count: Math.max(1, countNum || titles.length || 1),
                titles,
              };
            }
            syncPlaceholderFromState();
            if (wireProposalState.building) {
              updateActivity(
                wireProposalState.count > 1
                  ? "Preparing proposals…"
                  : "Preparing proposal…",
                startedAt,
              );
            }
            autoScroll.scrollToBottom();
          } else if (evType === "proposals" && proposalsEl) {
            clearPendingPlaceholder();
            proposalsRendered = true;
            const list = Array.isArray(ev.items)
              ? ev.items
              : Array.isArray(ev.proposals)
                ? ev.proposals
                : [];
            renderProposalsBlock(proposalsEl, list, ev.malformed || [], ev.message_id || "");
            autoScroll.scrollToBottom();
          } else if (evType === "done") {
            finalized = true;
            flushStreamRender.cancel();
            clearPendingPlaceholder();
            finalizeToolTrace();
            if (ev.thread?.id) {
              activeThreadId = String(ev.thread.id);
              upsertThreadMetadata(ev.thread);
            }
            const rawFinal = ev.clean_text ?? ev.content ?? ev.message?.content ?? fullText;
            const sanFinal = fenceTag
              ? sanitizeStreamingProposals(String(rawFinal), fenceTag, { isFinal: true })
              : { text: String(rawFinal), malformedBlocks: [] };
            const finalTxt = sanFinal.text;
            const malformedList =
              Array.isArray(ev.malformed) && ev.malformed.length
                ? ev.malformed
                : sanFinal.malformedBlocks;
            if (bodyEl && finalTxt) renderMarkdownFn(bodyEl, finalTxt);
            const finalProps = Array.isArray(ev.proposals)
              ? ev.proposals
              : Array.isArray(ev.message?.proposals)
                ? ev.message.proposals
                : [];
            if (proposalsEl && !proposalsRendered && (finalProps.length || malformedList.length)) {
              renderProposalsBlock(
                proposalsEl,
                finalProps,
                malformedList,
                ev.message?.id || ev.message_id || "",
              );
            }
            /** @type {AdvisorMessage} */
            const assistantRecord = {
              id: ev.message?.id || ev.message_id || "",
              role: "assistant",
              content: finalTxt,
              model: ev.model || ev.message?.model || "",
              proposals: finalProps,
              steps: [...liveSteps],
            };
            messages.push(assistantRecord);
            setStatus("Ready");
            if (bubble && bodyEl && (finalTxt || finalProps.length || malformedList.length)) {
              attachTurnFooter(bubble, bodyEl, assistantRecord, msg, resolvedExtraCtx);
            }
            if (reloadThreadOnDone && useThreads && activeThreadId) {
              shouldReloadAfterDone = true;
            }
            autoScroll.scrollToBottom();
          } else if (evType === "error") {
            finalized = true;
            flushStreamRender.cancel();
            clearPendingPlaceholder();
            finalizeToolTrace();
            const errMsg = String(ev.message || ev.error || "Advisor request failed.");
            if (bodyEl) bodyEl.textContent = errMsg;
            setStatus("Error");
            notify?.(errMsg, { tone: "danger" });
            if (bubble && bodyEl) {
              attachTurnFooter(
                bubble,
                bodyEl,
                { role: "assistant", content: errMsg, steps: [...liveSteps] },
                msg,
                resolvedExtraCtx,
              );
            }
          }
          onEvent?.(evType, ev);
        },
        { signal: activeAbort?.signal },
      );

      if (activeAbort?.signal?.aborted && !finalized) {
        renderCancelledTurn({ message: "Stopped." });
      } else if (shouldReloadAfterDone) {
        await selectThread(activeThreadId);
      }
    } catch (err) {
      flushStreamRender.cancel();
      clearPendingPlaceholder();
      finalizeToolTrace();
      const errObj = /** @type {{ name?: string, message?: string } | null} */ (err);
      if (errObj?.name === "AbortError") {
        renderCancelledTurn({ message: "Stopped." });
      } else {
        const detail = "Connection error while streaming.";
        if (bodyEl) bodyEl.textContent = detail;
        setStatus("Error");
        notify?.(detail, { tone: "danger" });
        if (bubble && bodyEl && !finalized) {
          attachTurnFooter(
            bubble,
            bodyEl,
            { role: "assistant", content: detail, steps: [...liveSteps] },
            msg,
            resolvedExtraCtx,
          );
        }
      }
    } finally {
      clearCancelTimer();
      flushStreamRender.cancel();
      activeAbort = null;
      activeStartedAt = 0;
      stopActivity();
      setBusy(false);
    }
  }

  /**
   * Populate the advisor composer textarea cleanly without auto-submitting.
   * @param {string} text
   * @param {{ focus?: boolean, flash?: boolean }} [opts]
   * @returns {void}
   */
  function prefill(text, { focus = true, flash = false } = {}) {
    if (!inputEl) return;
    inputEl.value = String(text ?? "");
    composerCtrl.resize();
    if (typeof Event !== "undefined" && typeof inputEl.dispatchEvent === "function") {
      try {
        inputEl.dispatchEvent(new Event("input", { bubbles: true }));
      } catch {
        // ignore in minimal shims
      }
    }
    if (flash) flashAutofilled(inputEl);
    if (focus && focusIfFinePointer(inputEl)) {
      try {
        inputEl.setSelectionRange?.(inputEl.value.length, inputEl.value.length);
      } catch {
        // ignore
      }
    }
  }

  /**
   * Open the advisor drawer (if wired), optionally ensure threads are loaded, and either
   * prefill or auto-send a prompt with optional extra context.
   *
   * @param {string} prompt
   * @param {OpenWithPromptOptions & Record<string, any>} [optsOrExtraCtx={}]
   * @returns {Promise<void>}
   */
  async function openWithPrompt(prompt, optsOrExtraCtx = {}) {
    const rawOpts = optsOrExtraCtx && typeof optsOrExtraCtx === "object" ? optsOrExtraCtx : {};
    const {
      autoSend = false,
      focus = true,
      flash = false,
      extraCtx,
      ...rest
    } = rawOpts;
    const mergedExtra =
      extraCtx && typeof extraCtx === "object" ? { ...rest, ...extraCtx } : { ...rest };

    drawerCtrl?.setOpen?.(true);
    if (useThreads && !activeThreadId) {
      await ensureLoaded();
    }
    if (autoSend) {
      await send(prompt, mergedExtra);
      return;
    }
    pendingExtraCtx = Object.keys(mergedExtra).length > 0 ? mergedExtra : null;
    prefill(prompt, { focus, flash });
  }

  /**
   * @param {string} text
   * @returns {void}
   */
  function setContextSubtitle(text) {
    if (contextSubtitleEl) contextSubtitleEl.textContent = String(text ?? "");
  }

  /** @returns {AdvisorControllerState} */
  function getState() {
    return {
      streaming,
      activeThreadId,
      threads: [...threads],
      messages: [...messages],
      loaded,
    };
  }

  const onStopClick = () => stop();
  const onThreadChange = () => {
    if (threadSelectEl) selectThread(threadSelectEl.value);
  };
  const onNewThreadClick = () => createThread();
  const onDeleteThreadClick = () => deleteThread(activeThreadId);

  /** @type {Document | HTMLElement | null} */
  const qpHost =
    quickPromptSelector
      ? quickPromptRoot || (typeof document !== "undefined" ? document : null)
      : null;

  /** @param {Event} e */
  const onQuickPromptClick = (e) => {
    if (!quickPromptSelector) return;
    const rawTarget = /** @type {Element | null} */ (e.target);
    const hit = /** @type {HTMLElement | null} */ (
      rawTarget?.closest?.(quickPromptSelector) ?? null
    );
    if (!hit) return;
    const promptText = String(
      hit.dataset?.quickPrompt ||
        hit.getAttribute?.("data-quick-prompt") ||
        hit.textContent ||
        "",
    ).trim();
    if (promptText) send(promptText);
  };

  stopBtn?.addEventListener("click", onStopClick);
  threadSelectEl?.addEventListener("change", onThreadChange);
  newThreadBtn?.addEventListener("click", onNewThreadClick);
  deleteThreadBtn?.addEventListener("click", onDeleteThreadClick);
  qpHost?.addEventListener("click", onQuickPromptClick);

  renderStarterPrompts();
  if (!useThreads) showEmptyStateIfNeeded();

  return {
    send,
    stop,
    isStreaming: () => streaming,
    getThreadId: () => activeThreadId,
    loadThreads,
    ensureLoaded,
    selectThread,
    createThread,
    deleteThread,
    renderStarterPrompts,
    refreshPrompts: renderStarterPrompts,
    openWithPrompt,
    prefill,
    setContextSubtitle,
    getState,
    getMessages: () => [...messages],
    getThreads: () => [...threads],
    clear() {
      messages = [];
      if (messagesEl) messagesEl.replaceChildren();
      showEmptyStateIfNeeded();
      syncStarterPromptsVisibility();
    },
    destroy() {
      clearCancelTimer();
      stopActivity();
      composerCtrl.destroy();
      autoScroll.destroy();
      stopBtn?.removeEventListener("click", onStopClick);
      threadSelectEl?.removeEventListener("change", onThreadChange);
      newThreadBtn?.removeEventListener("click", onNewThreadClick);
      deleteThreadBtn?.removeEventListener("click", onDeleteThreadClick);
      qpHost?.removeEventListener("click", onQuickPromptClick);
    },
  };
}
