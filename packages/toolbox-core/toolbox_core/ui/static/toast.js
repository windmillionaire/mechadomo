/* Personal Toolbox Shared UI Chassis — D8-A Fingernail-Free Clean Contrast Toasts & 5s Undo */

import { tbIcon } from "./icons.js";
import { animateExit } from "./motion.js";

/**
 * @typedef {"accent" | "ok" | "warm" | "danger"} ToastTone
 */

/**
 * @typedef {object} ToastOptions
 * @property {ToastTone | string} [tone]
 * @property {number} [durationMs]
 * @property {boolean} [persistent]
 * @property {string} [actionLabel]
 * @property {(() => void) | null} [onAction]
 * @property {string} [undoLabel]
 * @property {(() => void) | null} [onUndo]
 * @property {((info: { keepalive?: boolean, manual?: boolean }) => void) | null} [onCommit]
 * @property {((info: { undone: boolean, manual: boolean }) => void) | null} [onDismiss]
 * @property {string} [keepaliveUrl]
 * @property {string} [keepaliveMethod]
 * @property {string} [dedupeKey]
 * @property {HTMLElement | null} [host]
 */

/**
 * @typedef {object} UndoToastOptions
 * @property {(() => void) | null} [onUndo]
 * @property {((info: { keepalive?: boolean, manual?: boolean }) => void) | null} [onCommit]
 * @property {number} [durationMs]
 * @property {string} [undoLabel]
 * @property {ToastTone | string} [tone]
 * @property {string} [keepaliveUrl]
 * @property {string} [keepaliveMethod]
 * @property {string} [dedupeKey]
 * @property {HTMLElement | null} [host]
 */

/**
 * @typedef {object} ToastHandle
 * @property {HTMLDivElement} el
 * @property {() => void} dismiss
 * @property {() => void} undo
 * @property {() => void} action
 */

/**
 * @typedef {object} PendingUndoCommit
 * @property {string} keepaliveUrl
 * @property {string} keepaliveMethod
 * @property {((info: { keepalive?: boolean, manual?: boolean }) => void) | null} onCommit
 * @property {() => void} cancelTimer
 * @property {() => void} dismissEl
 */

/**
 * @typedef {HTMLElement & {
 *   showPopover?: () => void,
 *   hidePopover?: () => void,
 * }} PopoverHostElement
 */

const HAS_NATIVE_POPOVER =
  typeof HTMLElement !== "undefined" && Object.hasOwn(HTMLElement.prototype, "popover");

/** @type {Record<ToastTone, string>} */
const TONE_ICONS = {
  accent: "info",
  ok: "check",
  warm: "alert",
  danger: "alert",
};

/** @type {Map<symbol, PendingUndoCommit>} */
const _pendingCommits = new Map();
/** @type {WeakMap<Element, () => void>} */
const _toastEvictors = new WeakMap();
const MAX_VISIBLE_TOASTS = 2;
/** @type {HTMLDivElement | null} */
let _liveRegion = null;
let _lastAnnouncement = "";
let _pagehideWired = false;

/** @returns {HTMLDivElement} */
function ensureLiveRegion() {
  if (_liveRegion && _liveRegion.isConnected) return _liveRegion;
  _liveRegion = document.createElement("div");
  _liveRegion.className = "visually-hidden";
  _liveRegion.setAttribute("aria-live", "polite");
  _liveRegion.setAttribute("aria-atomic", "true");
  document.body.append(_liveRegion);
  return _liveRegion;
}

/**
 * Announce a status message via native ariaNotify() or a polite visually-hidden live region.
 * @param {string} message
 * @param {string} [priority="normal"]
 * @returns {void}
 */
export function ariaNotify(message, priority = "normal") {
  const clean = String(message || "").trim();
  if (!clean || typeof document === "undefined") return;
  const doc = /** @type {Document & { ariaNotify?: (msg: string, opts?: { priority?: string }) => void }} */ (
    document
  );
  if (typeof doc.ariaNotify === "function") {
    try {
      doc.ariaNotify(clean, { priority });
      return;
    } catch {
      // fall through to live region
    }
  }
  const region = ensureLiveRegion();
  // Append NBSP when identical to previous announcement so VoiceOver re-announces reliably
  const next = clean === _lastAnnouncement ? `${clean}\u00a0` : clean;
  _lastAnnouncement = next;
  region.textContent = "";
  queueMicrotask(() => {
    region.textContent = next;
  });
}

/**
 * @param {PopoverHostElement | null | undefined} host
 * @returns {void}
 */
function showHost(host) {
  if (!host) return;
  if (HAS_NATIVE_POPOVER && typeof host.showPopover === "function") {
    try {
      if (!host.matches(":popover-open")) host.showPopover();
      return;
    } catch {
      // fall through
    }
  }
  host.classList.add(":popover-open");
}

/**
 * @param {PopoverHostElement | null | undefined} host
 * @returns {void}
 */
function hideHost(host) {
  if (!host) return;
  if (HAS_NATIVE_POPOVER && typeof host.hidePopover === "function") {
    try {
      if (host.matches(":popover-open")) host.hidePopover();
      return;
    } catch {
      // fall through
    }
  }
  host.classList.remove(":popover-open");
}

/**
 * @param {HTMLElement | null} [customHost=null]
 * @returns {HTMLElement}
 */
function ensureToastHost(customHost = null) {
  if (customHost) return customHost;
  const elem = /** @type {(Element & { getHostElement?: () => HTMLElement }) | null} */ (
    document.querySelector("tb-toast-host")
  );
  if (elem && typeof elem.getHostElement === "function") {
    return elem.getHostElement();
  }
  let existing = document.getElementById("tb-toast-host");
  if (!existing) {
    existing = document.createElement("div");
    existing.id = "tb-toast-host";
    existing.className = "tb-toast-host";
    existing.setAttribute("popover", "manual");
    existing.setAttribute("role", "region");
    existing.setAttribute("aria-label", "Notifications");
    document.body.append(existing);
  }
  return existing;
}

/** @returns {void} */
function wirePagehideFlush() {
  if (_pagehideWired || typeof window === "undefined") return;
  _pagehideWired = true;
  window.addEventListener("pagehide", () => {
    flushPendingUndoCommits({ keepalive: true });
  });
}

/**
 * Snapshot & clear all pending undo commits BEFORE dismissing toasts and flush them
 * (using fetch(..., { keepalive: true }) when keepaliveUrl is provided).
 *
 * @param {{ keepalive?: boolean }} [options]
 * @returns {void}
 */
export function flushPendingUndoCommits({ keepalive = true } = {}) {
  const entries = Array.from(_pendingCommits.entries());
  _pendingCommits.clear();
  const isUnload = Boolean(keepalive);
  for (const [, entry] of entries) {
    entry.cancelTimer();
    entry.dismissEl();
    const runOnCommit = () => {
      if (typeof entry.onCommit !== "function") return;
      try {
        entry.onCommit({ keepalive: isUnload });
      } catch {
        // ignore callback errors during unload
      }
    };
    if (entry.keepaliveUrl) {
      let req = null;
      try {
        req = fetch(entry.keepaliveUrl, {
          method: entry.keepaliveMethod || "DELETE",
          credentials: "same-origin",
          keepalive: isUnload,
        }).catch(() => undefined);
      } catch {
        // ignore network errors during unload
      }
      if (!isUnload && req) {
        req.finally(runOnCommit);
      } else {
        runOnCommit();
      }
    } else {
      runOnCommit();
    }
  }
}

/**
 * Show a D8-A fingernail-free clean contrast toast with flush 2px bottom countdown bar,
 * hover/focus timer pause, modal-dialog deferral, and ariaNotify() announcements.
 *
 * @param {string} message
 * @param {ToastOptions} [options]
 * @returns {ToastHandle}
 */
export function showToast(
  message,
  {
    tone = "accent",
    durationMs = 4500,
    persistent = false,
    actionLabel = "",
    onAction = null,
    undoLabel = "",
    onUndo = null,
    onCommit = null,
    onDismiss = null,
    keepaliveUrl = "",
    keepaliveMethod = "DELETE",
    dedupeKey = "",
    host = null,
  } = {},
) {
  wirePagehideFlush();
  const hostEl = ensureToastHost(host);
  const safeTone = /** @type {ToastTone} */ (tone in TONE_ICONS ? tone : "accent");
  const isPersistent = Boolean(persistent) || durationMs === 0 || durationMs === Infinity;
  const effectiveDuration = Number.isFinite(durationMs) && durationMs > 0 ? durationMs : 4500;
  const effectiveKey = dedupeKey
    ? String(dedupeKey)
    : `${safeTone}|${String(message || "").trim()}|${String(actionLabel || "")}|${String(undoLabel || "")}`;

  // Deduplicate identical visible toasts and cap stack height to MAX_VISIBLE_TOASTS
  const activeChildren = Array.from(hostEl.children || []).filter(
    (child) => !child.hasAttribute?.("data-closing"),
  );
  for (const existing of activeChildren) {
    if (/** @type {HTMLElement} */ (existing).dataset?.tbToastKey === effectiveKey) {
      const evict = _toastEvictors.get(existing);
      if (evict) evict();
      else existing.remove?.();
    }
  }
  const remaining = Array.from(hostEl.children || []).filter(
    (child) => !child.hasAttribute?.("data-closing"),
  );
  while (remaining.length >= MAX_VISIBLE_TOASTS) {
    const candidate =
      remaining.find(
        (el) =>
          /** @type {HTMLElement} */ (el).dataset?.hasUndo !== "true" &&
          /** @type {HTMLElement} */ (el).dataset?.persistent !== "true",
      ) || remaining[0];
    if (!candidate) break;
    const idx = remaining.indexOf(candidate);
    if (idx >= 0) remaining.splice(idx, 1);
    const evict = _toastEvictors.get(candidate);
    if (evict) evict();
    else candidate.remove?.();
  }

  const priorFocus =
    typeof document !== "undefined" &&
    typeof HTMLElement !== "undefined" &&
    document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;

  const toast = document.createElement("div");
  toast.className = "tb-toast";
  toast.dataset.tone = safeTone;
  toast.dataset.tbToastKey = effectiveKey;
  if (undoLabel && typeof onUndo === "function") {
    toast.dataset.hasUndo = "true";
  }
  if (isPersistent) {
    toast.dataset.persistent = "true";
  } else {
    toast.style.setProperty("--toast-ms", `${effectiveDuration}ms`);
  }

  const msgWrap = document.createElement("div");
  msgWrap.className = "tb-toast-msg";
  const ico = tbIcon(TONE_ICONS[safeTone], { className: "tb-toast-ico" });
  const textSpan = document.createElement("span");
  textSpan.textContent = String(message || "");
  msgWrap.append(ico, textSpan);

  const actions = document.createElement("div");
  actions.className = "tb-toast-actions";

  let finished = false;
  /** @type {number | null} */
  let timerId = null;
  let remainingMs = effectiveDuration;
  let startedAt = 0;
  let hovered = false;
  let focused = false;
  const commitKey = Symbol("tb-toast-commit");

  const cancelTimer = () => {
    if (timerId !== null) {
      window.clearTimeout(timerId);
      timerId = null;
    }
  };

  const cleanupHostIfEmpty = () => {
    if (hostEl.childElementCount === 0) {
      hideHost(hostEl);
    }
  };

  const restoreFocusIfNeeded = () => {
    if (typeof document === "undefined" || !toast.contains(document.activeElement)) return;
    const sibling =
      /** @type {HTMLElement | null} */ (toast.nextElementSibling || toast.previousElementSibling);
    const siblingBtn = /** @type {HTMLElement | null} */ (sibling?.querySelector("button"));
    if (siblingBtn && typeof siblingBtn.focus === "function") {
      siblingBtn.focus({ preventScroll: true });
      return;
    }
    if (priorFocus && priorFocus.isConnected && typeof priorFocus.focus === "function") {
      priorFocus.focus({ preventScroll: true });
    }
  };

  /** @param {{ immediate?: boolean }} [opts] */
  const removeEl = ({ immediate = false } = {}) => {
    if (immediate) {
      toast.remove();
      cleanupHostIfEmpty();
      return;
    }
    animateExit(
      toast,
      () => {
        toast.remove();
        cleanupHostIfEmpty();
      },
      { attr: "data-closing", timeoutMs: 220 },
    );
  };

  /** @param {boolean} [fromManualClose=false] */
  const commitAndDismiss = (fromManualClose = false) => {
    if (finished) return;
    finished = true;
    cancelTimer();
    _pendingCommits.delete(commitKey);
    if (fromManualClose) restoreFocusIfNeeded();
    removeEl();

    const runCommit = () => {
      if (typeof onCommit === "function") onCommit({ manual: fromManualClose });
    };
    if (keepaliveUrl) {
      fetch(keepaliveUrl, {
        method: keepaliveMethod || "DELETE",
        credentials: "same-origin",
        keepalive: true,
      })
        .catch(() => undefined)
        .finally(runCommit);
    } else {
      runCommit();
    }
    if (typeof onDismiss === "function") onDismiss({ undone: false, manual: fromManualClose });
  };

  const triggerUndo = () => {
    if (finished) return;
    finished = true;
    cancelTimer();
    _pendingCommits.delete(commitKey);
    restoreFocusIfNeeded();
    removeEl();
    if (typeof onUndo === "function") onUndo();
    if (typeof onDismiss === "function") onDismiss({ undone: true, manual: true });
    ariaNotify("Action undone.");
  };

  const triggerAction = () => {
    if (finished) return;
    finished = true;
    cancelTimer();
    _pendingCommits.delete(commitKey);
    restoreFocusIfNeeded();
    removeEl();
    if (typeof onAction === "function") onAction();
    if (typeof onDismiss === "function") onDismiss({ undone: false, manual: true });
  };

  if (actionLabel && typeof onAction === "function") {
    const actionBtn = document.createElement("button");
    actionBtn.type = "button";
    actionBtn.className = "tb-toast-action";
    const aSpan = document.createElement("span");
    aSpan.textContent = actionLabel;
    actionBtn.append(aSpan);
    actionBtn.addEventListener("click", triggerAction);
    actions.append(actionBtn);
  }

  if (undoLabel && typeof onUndo === "function") {
    const undoBtn = document.createElement("button");
    undoBtn.type = "button";
    undoBtn.className = "tb-toast-undo";
    const uSpan = document.createElement("span");
    uSpan.textContent = undoLabel;
    undoBtn.append(uSpan);
    undoBtn.addEventListener("click", triggerUndo);
    actions.append(undoBtn);
  }

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn-icon btn-icon-ghost";
  closeBtn.setAttribute("aria-label", "Dismiss notification");
  closeBtn.append(tbIcon("close"));
  closeBtn.addEventListener("click", () => commitAndDismiss(true));
  actions.append(closeBtn);

  toast.append(msgWrap, actions);

  if (!isPersistent) {
    const timerBar = document.createElement("div");
    timerBar.className = "tb-toast-timer";
    timerBar.setAttribute("aria-hidden", "true");
    toast.append(timerBar);
  }

  if (typeof onCommit === "function" || keepaliveUrl) {
    _pendingCommits.set(commitKey, {
      keepaliveUrl,
      keepaliveMethod,
      onCommit,
      cancelTimer,
      dismissEl: () => removeEl({ immediate: true }),
    });
  }

  const pause = () => {
    if (finished || isPersistent || timerId === null) return;
    cancelTimer();
    if (startedAt > 0) {
      const elapsed = performance.now() - startedAt;
      remainingMs = Math.max(250, remainingMs - elapsed);
      startedAt = 0;
    }
    toast.dataset.paused = "true";
  };

  const schedule = () => {
    if (finished || isPersistent || hovered || focused) return;
    cancelTimer();
    if (document.querySelector("dialog:modal")) {
      startedAt = 0;
      toast.dataset.paused = "true";
      timerId = window.setTimeout(() => {
        timerId = null;
        schedule();
      }, 500);
      return;
    }
    delete toast.dataset.paused;
    startedAt = performance.now();
    timerId = window.setTimeout(() => {
      timerId = null;
      if (document.querySelector("dialog:modal")) {
        startedAt = 0;
        toast.dataset.paused = "true";
        schedule();
        return;
      }
      commitAndDismiss(false);
    }, remainingMs);
  };

  const canHover =
    typeof window === "undefined" ||
    typeof window.matchMedia !== "function" ||
    window.matchMedia("(hover: hover)").matches;

  if (!isPersistent && canHover) {
    toast.addEventListener("mouseenter", () => {
      hovered = true;
      pause();
    });
    toast.addEventListener("mouseleave", () => {
      hovered = false;
      schedule();
    });
  }
  if (!isPersistent) {
    toast.addEventListener("focusin", () => {
      focused = true;
      pause();
    });
    toast.addEventListener("focusout", (e) => {
      const related = /** @type {Node | null} */ (e.relatedTarget);
      if (!toast.contains(related)) {
        focused = false;
        schedule();
      }
    });
  }

  _toastEvictors.set(toast, () => {
    if (finished) return;
    finished = true;
    cancelTimer();
    _pendingCommits.delete(commitKey);
    removeEl({ immediate: true });
    if (keepaliveUrl) {
      fetch(keepaliveUrl, {
        method: keepaliveMethod || "DELETE",
        credentials: "same-origin",
        keepalive: true,
      }).catch(() => undefined);
    } else if (typeof onCommit === "function") {
      onCommit({ manual: false });
    }
  });

  hostEl.append(toast);
  showHost(hostEl);
  schedule();

  const hasAction = Boolean(
    (undoLabel && typeof onUndo === "function") ||
      (actionLabel && typeof onAction === "function"),
  );
  ariaNotify(hasAction ? `${message}. Actions available.` : message);

  return {
    el: toast,
    dismiss: () => commitAndDismiss(true),
    undo: triggerUndo,
    action: triggerAction,
  };
}

/**
 * Convenience helper for destructive 5-second Undo toasts with keepalive flush support.
 *
 * @param {string} message
 * @param {UndoToastOptions} [options]
 * @returns {ToastHandle}
 */
export function showUndoToast(
  message,
  {
    onUndo = null,
    onCommit = null,
    durationMs = 5000,
    undoLabel = "Undo",
    tone = "accent",
    keepaliveUrl = "",
    keepaliveMethod = "DELETE",
    host = null,
  } = {},
) {
  return showToast(message, {
    tone,
    durationMs,
    undoLabel,
    onUndo,
    onCommit,
    keepaliveUrl,
    keepaliveMethod,
    host,
  });
}

const BaseElement = /** @type {typeof HTMLElement} */ (
  typeof HTMLElement !== "undefined" ? HTMLElement : class {}
);

/** Light-DOM Custom Element: <tb-toast-host></tb-toast-host> */
export class TbToastHostElement extends BaseElement {
  constructor() {
    super();
    /** @type {HTMLDivElement | null} */
    this._host = null;
  }

  connectedCallback() {
    if (!this._host) {
      const host = document.createElement("div");
      host.className = "tb-toast-host";
      host.setAttribute("popover", "manual");
      host.setAttribute("role", "region");
      host.setAttribute("aria-label", "Notifications");
      this._host = host;
      this.append(host);
    }
  }

  /** @returns {HTMLDivElement} */
  getHostElement() {
    if (!this._host) this.connectedCallback();
    return /** @type {HTMLDivElement} */ (this._host);
  }

  /**
   * @param {string} message
   * @param {ToastOptions} [opts]
   * @returns {ToastHandle}
   */
  show(message, opts = {}) {
    return showToast(message, { ...opts, host: this.getHostElement() });
  }

  /**
   * @param {string} message
   * @param {UndoToastOptions} [opts]
   * @returns {ToastHandle}
   */
  showUndo(message, opts = {}) {
    return showUndoToast(message, { ...opts, host: this.getHostElement() });
  }
}

/** @returns {void} */
export function registerToastHostElement() {
  if (typeof customElements !== "undefined" && !customElements.get("tb-toast-host")) {
    customElements.define("tb-toast-host", TbToastHostElement);
  }
}

registerToastHostElement();
