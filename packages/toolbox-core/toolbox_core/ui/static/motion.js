/* Personal Toolbox Shared UI Chassis — Smooth Transitions, Mobile Keyboard & Focus Primitives */

/**
 * @typedef {object} FocusIfFinePointerOptions
 * @property {boolean} [preventScroll]
 * @property {boolean} [force]
 */

/**
 * @typedef {object} AnimateExitOptions
 * @property {string} [attr]
 * @property {number} [timeoutMs]
 */

/**
 * @typedef {object} CommitTransitionOptions
 * @property {string} [label]
 * @property {boolean} [viewTransition]
 */

/**
 * @typedef {object} CommitEntry
 * @property {() => any} fn
 * @property {string} label
 * @property {boolean} viewTransition
 * @property {(ok: boolean) => void} resolve
 */

/**
 * @typedef {object} QueryEpochToken
 * @property {number} epoch
 * @property {AbortSignal | undefined} signal
 * @property {() => boolean} isCurrent
 */

/**
 * @typedef {object} QueryEpoch
 * @property {() => QueryEpochToken} next
 * @property {() => number} abort
 * @property {() => number} current
 * @property {(token: number) => boolean} isCurrent
 */

/**
 * @typedef {object} SwapPanelOptions
 * @property {boolean} [lockHeight]
 * @property {string} [revealSelector]
 */

/**
 * @typedef {object} PreserveViewportStateOptions
 * @property {HTMLElement | null} [focusContainer]
 */

/**
 * @typedef {object} ObserveResizeOptions
 * @property {boolean} [throttle]
 */

/**
 * @typedef {object} ResizeHandle
 * @property {() => void} disconnect
 * @property {() => void} destroy
 */

/**
 * @typedef {object} ViewportSyncState
 * @property {boolean} kbOpen
 * @property {number} height
 * @property {number} bottomInset
 * @property {number} offsetTop
 * @property {number} dialogMaxH
 */

/**
 * @typedef {object} ViewportSyncController
 * @property {() => void} sync
 * @property {() => ViewportSyncState} getState
 * @property {() => void} destroy
 */

/**
 * @typedef {object} FocusLocator
 * @property {() => Element | null} find
 * @property {number | null} selectionStart
 * @property {number | null} selectionEnd
 */

/** @type {MediaQueryList | null} */
let _reducedMotionMql = null;
/** @type {MediaQueryList | null} */
let _finePointerMql = null;
/** @type {boolean | undefined} */
let _supportsDisplayTransition;

/**
 * True when the user prefers reduced motion.
 * @returns {boolean}
 */
export function prefersReducedMotion() {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  if (!_reducedMotionMql) {
    _reducedMotionMql = window.matchMedia("(prefers-reduced-motion: reduce)");
  }
  return Boolean(_reducedMotionMql.matches);
}

/**
 * True when the primary pointer is fine + hover-capable (desktop mouse/trackpad).
 * @returns {boolean}
 */
export function isFinePointer() {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  if (!_finePointerMql) {
    _finePointerMql = window.matchMedia("(hover: hover) and (pointer: fine)");
  }
  return Boolean(_finePointerMql.matches);
}

/**
 * Focus an element only on fine-pointer (desktop) devices unless `force: true` is passed,
 * preventing mobile modals/drawers from slamming open the virtual keyboard on entry.
 *
 * @param {HTMLElement | null | undefined} el
 * @param {FocusIfFinePointerOptions} [options]
 * @returns {boolean}
 */
export function focusIfFinePointer(el, { preventScroll = true, force = false } = {}) {
  if (!el || typeof el.focus !== "function") return false;
  if (!force && !isFinePointer()) return false;
  try {
    el.focus({ preventScroll: Boolean(preventScroll) });
  } catch {
    el.focus();
  }
  return true;
}

/**
 * Reduced-motion-aware scrollIntoView wrapper: downgrades "smooth" to "instant"
 * when prefers-reduced-motion: reduce is active, defaulting to nearest alignment.
 *
 * @param {Element | null | undefined} el
 * @param {ScrollIntoViewOptions} [opts]
 * @returns {void}
 */
export function scrollIntoViewSafe(el, opts = {}) {
  if (!el || typeof el.scrollIntoView !== "function") return;
  const { block = "nearest", inline = "nearest", behavior = "smooth", ...rest } = opts || {};
  const effectiveBehavior = prefersReducedMotion() && behavior === "smooth" ? "instant" : behavior;
  try {
    el.scrollIntoView({ block, inline, behavior: effectiveBehavior, ...rest });
  } catch {
    el.scrollIntoView(block === "start");
  }
}

/**
 * Coalesce high-frequency callbacks (pointermove, resize, visualViewport) to one call per rAF.
 *
 * @template {(...args: any[]) => any} T
 * @param {T} fn
 * @returns {((...args: Parameters<T>) => void) & { cancel: () => void, flush: () => void }}
 */
export function rafThrottle(fn) {
  /** @type {number | null} */
  let frameId = null;
  /** @type {any[] | null} */
  let lastArgs = null;
  /** @type {any} */
  let lastThis = null;

  /** @type {(cb: () => void) => number} */
  const schedule =
    typeof window !== "undefined" && typeof window.requestAnimationFrame === "function"
      ? (cb) => window.requestAnimationFrame(cb)
      : (cb) => /** @type {number} */ (/** @type {unknown} */ (setTimeout(cb, 16)));

  /** @type {(id: number) => void} */
  const cancelSchedule =
    typeof window !== "undefined" && typeof window.cancelAnimationFrame === "function"
      ? (id) => window.cancelAnimationFrame(id)
      : (id) => clearTimeout(id);

  function invoke() {
    frameId = null;
    const args = lastArgs;
    const ctx = lastThis;
    lastArgs = null;
    lastThis = null;
    if (args) fn.apply(ctx, args);
  }

  /**
   * @this {any}
   * @param {Parameters<T>} args
   * @returns {void}
   */
  function throttled(...args) {
    lastArgs = args;
    lastThis = this;
    if (frameId === null) {
      frameId = schedule(invoke);
    }
  }

  throttled.cancel = () => {
    if (frameId !== null) {
      cancelSchedule(frameId);
      frameId = null;
    }
    lastArgs = null;
    lastThis = null;
  };

  throttled.flush = () => {
    if (frameId !== null) {
      cancelSchedule(frameId);
      invoke();
    }
  };

  return throttled;
}

/**
 * Probe genuine discrete `display` transition support (guards against Firefox bug 1882408
 * where CSS.supports('transition-behavior', 'allow-discrete') returns true without transitioning display).
 * @returns {boolean}
 */
export function canTransitionDisplay() {
  if (_supportsDisplayTransition !== undefined) return _supportsDisplayTransition;
  if (
    typeof window === "undefined" ||
    typeof document === "undefined" ||
    !document.body ||
    typeof CSS === "undefined" ||
    typeof CSS.supports !== "function" ||
    !CSS.supports("transition-behavior", "allow-discrete")
  ) {
    return false;
  }
  const probe = document.createElement("div");
  probe.style.cssText =
    "position:fixed;visibility:hidden;pointer-events:none;transition:display 1s allow-discrete !important;display:block;";
  document.body.appendChild(probe);
  try {
    void getComputedStyle(probe).display;
    probe.style.display = "none";
    _supportsDisplayTransition = getComputedStyle(probe).display === "block";
  } catch {
    _supportsDisplayTransition = false;
  } finally {
    probe.remove();
  }
  return _supportsDisplayTransition;
}

/**
 * True when the browser natively supports top-layer exit transitions (`overlay` + discrete `display`).
 * @returns {boolean}
 */
export function canTransitionTopLayerExit() {
  if (typeof CSS === "undefined" || typeof CSS.supports !== "function") return false;
  return CSS.supports("overlay", "auto") && canTransitionDisplay();
}

/**
 * Animate an element's exit by setting `attr` (default `data-closing`), waiting for any
 * running animations on the element/subtree (capped by `timeoutMs`), and invoking `onDone`
 * only if the element was not re-opened mid-exit.
 *
 * @param {Element | null | undefined} el
 * @param {(() => void) | null} [onDone]
 * @param {AnimateExitOptions} [options]
 * @returns {Promise<boolean>}
 */
export function animateExit(el, onDone = null, { attr = "data-closing", timeoutMs = 260 } = {}) {
  if (!el) {
    if (typeof onDone === "function") onDone();
    return Promise.resolve(false);
  }

  el.setAttribute(attr, "");

  const animations =
    typeof el.getAnimations === "function" ? el.getAnimations({ subtree: true }) : [];

  if (animations.length === 0) {
    el.removeAttribute(attr);
    if (typeof onDone === "function") onDone();
    return Promise.resolve(true);
  }

  /** @type {ReturnType<typeof setTimeout> | null} */
  let timerId = null;
  const timeout = new Promise((resolve) => {
    timerId = setTimeout(resolve, Math.max(0, Number(timeoutMs) || 260));
  });

  return Promise.race([
    Promise.allSettled(animations.map((a) => a.finished)),
    timeout,
  ]).then(() => {
    if (timerId !== null) clearTimeout(timerId);
    // Abort close if element was re-opened while exit animation was running
    if (!el.hasAttribute(attr)) return false;
    el.removeAttribute(attr);
    if (typeof onDone === "function") onDone();
    return true;
  });
}

/* ===== Batched, Serialized DOM Transition Commits (distilled from lagniappe EXP-039) ===== */

/** @type {CommitEntry[]} */
let _pendingBatch = [];
let _batchScheduled = false;
/** @type {Promise<void>} */
let _transitionQueue = Promise.resolve();
let _transitionDepth = 0;

/** @returns {boolean} */
function _isDevHost() {
  if (typeof window === "undefined") return false;
  const host = String(window.location?.hostname || "");
  return host === "localhost" || host === "127.0.0.1" || host === "[::1]";
}

/**
 * @param {CommitEntry} entry
 * @returns {void}
 */
function _runEntry(entry) {
  const start = typeof performance !== "undefined" ? performance.now() : 0;
  try {
    const result = entry.fn();
    if (result && typeof result.then === "function" && _isDevHost()) {
      console.warn(
        `[toolbox-motion] commitTransition(${entry.label || "anonymous"}) callback returned a Promise; finish async work before committing DOM.`,
      );
    }
    if (start && _isDevHost()) {
      const elapsed = performance.now() - start;
      if (elapsed > 50) {
        console.warn(
          `[toolbox-motion] slow DOM commit (${elapsed.toFixed(1)}ms)${entry.label ? ` [${entry.label}]` : ""}`,
        );
      }
    }
    entry.resolve(true);
  } catch (err) {
    console.error(`[toolbox-motion] commitTransition error${entry.label ? ` [${entry.label}]` : ""}:`, err);
    entry.resolve(false);
  }
}

/**
 * @param {CommitEntry[]} batch
 * @returns {Promise<void>}
 */
function _flushBatch(batch) {
  const doc = /** @type {Document & { startViewTransition?: (cb: () => void) => { ready?: Promise<unknown>, finished?: Promise<unknown> } }} */ (
    typeof document !== "undefined" ? document : /** @type {unknown} */ ({})
  );
  const wantsVt =
    batch.some((e) => e.viewTransition) &&
    !prefersReducedMotion() &&
    typeof document !== "undefined" &&
    typeof doc.startViewTransition === "function";

  const execute = () => {
    _transitionDepth += 1;
    try {
      for (const entry of batch) {
        _runEntry(entry);
      }
    } finally {
      _transitionDepth -= 1;
    }
  };

  if (wantsVt && typeof doc.startViewTransition === "function") {
    try {
      const vt = doc.startViewTransition(execute);
      if (vt && vt.ready) vt.ready.catch(() => undefined);
      return vt && vt.finished
        ? vt.finished.then(() => undefined).catch(() => undefined)
        : Promise.resolve();
    } catch {
      execute();
      return Promise.resolve();
    }
  }

  execute();
  return Promise.resolve();
}

/**
 * Batch synchronous DOM commits in the same turn (one microtask flush), serialize overlapping
 * batches, guard re-entrancy, and isolate per-entry errors.
 * `viewTransition: true` is strictly opt-in for macro view/tab switches (default false).
 *
 * @param {() => any} fn
 * @param {CommitTransitionOptions} [options]
 * @returns {Promise<boolean>}
 */
export function commitTransition(fn, { label = "", viewTransition = false } = {}) {
  if (typeof fn !== "function") return Promise.resolve(false);

  // Re-entrancy guard: nested calls execute inline without deadlocking the queue
  if (_transitionDepth > 0) {
    return new Promise((resolve) => {
      _runEntry({ fn, label, viewTransition: false, resolve });
    });
  }

  return new Promise((resolve) => {
    _pendingBatch.push({ fn, label, viewTransition: Boolean(viewTransition), resolve });
    if (!_batchScheduled) {
      _batchScheduled = true;
      queueMicrotask(() => {
        const batch = _pendingBatch;
        _pendingBatch = [];
        _batchScheduled = false;
        _transitionQueue = _transitionQueue.then(() => _flushBatch(batch));
      });
    }
  });
}

/**
 * Monotonic epoch + AbortController coordinator so stale async fetches never overwrite newer UI state.
 * @returns {QueryEpoch}
 */
export function createQueryEpoch() {
  let epoch = 0;
  /** @type {AbortController | null} */
  let activeController = null;

  /** @returns {number} */
  function abort() {
    epoch += 1;
    if (activeController) {
      try {
        activeController.abort();
      } catch {
        // ignore
      }
      activeController = null;
    }
    return epoch;
  }

  /** @returns {QueryEpochToken} */
  function next() {
    const token = abort();
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    activeController = controller;
    const signal = controller ? controller.signal : undefined;
    return {
      epoch: token,
      signal,
      isCurrent: () => token === epoch && !(signal && signal.aborted),
    };
  }

  return {
    next,
    abort,
    current: () => epoch,
    isCurrent: (token) => token === epoch,
  };
}

/**
 * Zero-jiggle panel/tab/mode swapper.
 * Applies `applyFn` synchronously (so callers can read updated DOM state immediately),
 * optionally locks container height across the frame to avoid collapse jumps, and triggers
 * a subtle compositor-only reveal on newly visible panels when motion is allowed.
 *
 * @param {HTMLElement | null | undefined} container
 * @param {() => void} applyFn
 * @param {SwapPanelOptions} [options]
 * @returns {void}
 */
export function swapPanel(container, applyFn, { lockHeight = false, revealSelector = "" } = {}) {
  if (typeof applyFn !== "function") return;
  const reduced = prefersReducedMotion();
  let prevHeight = 0;

  if (lockHeight && container && !reduced && typeof container.getBoundingClientRect === "function") {
    prevHeight = Math.round(container.getBoundingClientRect().height);
    if (prevHeight > 0) {
      container.style.minBlockSize = `${prevHeight}px`;
    }
  }

  /** @type {Set<HTMLElement>} */
  const prevHidden = new Set();
  if (container && !reduced) {
    const candidates = /** @type {NodeListOf<HTMLElement>} */ (
      revealSelector
        ? container.querySelectorAll(revealSelector)
        : container.querySelectorAll("[data-pane], [role='tabpanel'], .tb-panel-swap")
    );
    for (const node of candidates) {
      if (node.hidden) {
        node.removeAttribute("data-tb-reveal");
        prevHidden.add(node);
      }
    }
  }

  try {
    applyFn();
  } finally {
    if (prevHeight > 0 && container) {
      const release = () => {
        container.style.minBlockSize = "";
      };
      if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
        window.requestAnimationFrame(() => window.requestAnimationFrame(release));
      } else {
        release();
      }
    }
  }

  if (!reduced && prevHidden.size > 0) {
    for (const node of prevHidden) {
      if (!node.hidden) {
        node.setAttribute("data-tb-reveal", "");
        const cleanup = () => node.removeAttribute("data-tb-reveal");
        node.addEventListener?.("animationend", cleanup, { once: true });
        node.addEventListener?.("animationcancel", cleanup, { once: true });
      }
    }
  }
}

/**
 * @param {string} val
 * @returns {string}
 */
function _escapeSelector(val) {
  const s = String(val || "");
  if (typeof CSS !== "undefined" && typeof CSS.escape === "function") {
    return CSS.escape(s);
  }
  return s.replace(/([^\w-])/g, "\\$1");
}

/**
 * @param {Element | null} el
 * @param {Element | null} root
 * @returns {FocusLocator | null}
 */
function _buildFocusLocator(el, root) {
  if (!el || !root || !root.contains(el)) return null;
  const inputLike = /** @type {HTMLInputElement} */ (el);
  const selectionStart = typeof inputLike.selectionStart === "number" ? inputLike.selectionStart : null;
  const selectionEnd = typeof inputLike.selectionEnd === "number" ? inputLike.selectionEnd : null;

  if (el.id) {
    return {
      find: () => root.querySelector(`#${_escapeSelector(el.id)}`),
      selectionStart,
      selectionEnd,
    };
  }
  for (const attr of ["data-focus-key", "data-key", "data-id", "name"]) {
    const val = el.getAttribute?.(attr);
    if (val) {
      const tag = el.tagName ? el.tagName.toLowerCase() : "";
      const selector = `${tag}[${attr}="${_escapeSelector(val)}"]`;
      return {
        find: () => root.querySelector(selector),
        selectionStart,
        selectionEnd,
      };
    }
  }
  return null;
}

/**
 * Preserve scroll offsets and (when detached) focused descendant across full-container
 * DOM re-renders (e.g., `replaceChildren()`).
 *
 * @template T
 * @param {HTMLElement | Window | null | undefined} scroller
 * @param {() => T} mutateFn
 * @param {PreserveViewportStateOptions} [options]
 * @returns {T | undefined}
 */
export function preserveViewportState(scroller, mutateFn, { focusContainer = null } = {}) {
  if (typeof mutateFn !== "function") return undefined;

  const isWindow = !scroller || (typeof window !== "undefined" && scroller === window);
  const scrollerEl = isWindow ? null : /** @type {HTMLElement} */ (scroller);
  const scrollTop = isWindow
    ? typeof window !== "undefined"
      ? window.scrollY
      : 0
    : scrollerEl?.scrollTop || 0;
  const scrollLeft = isWindow
    ? typeof window !== "undefined"
      ? window.scrollX
      : 0
    : scrollerEl?.scrollLeft || 0;

  const focusRoot = focusContainer || (isWindow ? document.body : scrollerEl);
  const active = typeof document !== "undefined" ? document.activeElement : null;
  const locator = active && active !== document.body ? _buildFocusLocator(active, focusRoot) : null;

  const result = mutateFn();

  if (isWindow) {
    if (typeof window !== "undefined" && typeof window.scrollTo === "function") {
      window.scrollTo(scrollLeft, scrollTop);
    }
  } else if (scrollerEl) {
    const maxTop = Math.max(0, (scrollerEl.scrollHeight || 0) - (scrollerEl.clientHeight || 0));
    const maxLeft = Math.max(0, (scrollerEl.scrollWidth || 0) - (scrollerEl.clientWidth || 0));
    scrollerEl.scrollTop = Math.min(scrollTop, maxTop);
    scrollerEl.scrollLeft = Math.min(scrollLeft, maxLeft);
  }

  if (locator && (!active || !active.isConnected)) {
    const replacement = /** @type {(HTMLElement & { setSelectionRange?: (s: number, e: number) => void }) | null} */ (
      locator.find()
    );
    if (replacement && typeof replacement.focus === "function") {
      try {
        replacement.focus({ preventScroll: true });
      } catch {
        replacement.focus();
      }
      if (
        locator.selectionStart !== null &&
        typeof replacement.setSelectionRange === "function"
      ) {
        try {
          replacement.setSelectionRange(locator.selectionStart, locator.selectionEnd ?? locator.selectionStart);
        } catch {
          // ignore non-selectable input types
        }
      }
    }
  }

  return result;
}

/**
 * ResizeObserver wrapper (rAF-throttled by default) for Leaflet maps, SVG charts, and sticky bars.
 * Falls back to window resize if ResizeObserver is unavailable.
 *
 * @param {Element | null | undefined} el
 * @param {(rect: DOMRectReadOnly | { width: number, height: number }, entry?: ResizeObserverEntry) => void} cb
 * @param {ObserveResizeOptions} [options]
 * @returns {ResizeHandle}
 */
export function observeResize(el, cb, { throttle = true } = {}) {
  if (!el || typeof cb !== "function") {
    return { disconnect() {}, destroy() {} };
  }
  const throttled = throttle ? rafThrottle(cb) : null;
  const handler = throttled || cb;

  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (entry) handler(entry.contentRect, entry);
    });
    ro.observe(el);
    const disconnect = () => {
      throttled?.cancel();
      ro.disconnect();
    };
    return { disconnect, destroy: disconnect };
  }

  const onResize = () => handler(el.getBoundingClientRect?.() || { width: 0, height: 0 });
  if (typeof window !== "undefined") window.addEventListener("resize", onResize);
  const disconnect = () => {
    throttled?.cancel();
    if (typeof window !== "undefined") window.removeEventListener("resize", onResize);
  };
  return { disconnect, destroy: disconnect };
}

/* ===== Unified Visual-Viewport & Mobile On-Screen Keyboard Controller ===== */

/** @type {ViewportSyncController | null} */
let _viewportController = null;

/**
 * @param {Element | null} el
 * @returns {boolean}
 */
function _isEditableElement(el) {
  if (!el) return false;
  const htmlEl = /** @type {HTMLElement} */ (el);
  if (htmlEl.isContentEditable) return true;
  const tag = String(el.tagName || "").toUpperCase();
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (tag !== "INPUT") return false;
  const type = String(/** @type {HTMLInputElement} */ (el).type || "text").toLowerCase();
  return !["checkbox", "radio", "range", "color", "file", "hidden", "submit", "button", "reset", "image"].includes(
    type,
  );
}

/**
 * Install the single rAF-coalesced visualViewport + focus keyboard sync controller on `:root`.
 * - Tracks orientation-aware baseline height to avoid iOS vv.offsetTop pan-bounce.
 * - Ignores pinch-zoom (vv.scale > 1.05).
 * - Uses hysteresis (>100px open / <60px close) to prevent oscillation.
 * - Publishes --tb-vv-height, --tb-vv-bottom-inset, --tb-vv-offset-top, --tb-dialog-max-h,
 *   and :root[data-kb-open="true"] (plus syncs open <dialog> elements).
 *
 * @returns {ViewportSyncController}
 */
export function initViewportSync() {
  if (_viewportController) return _viewportController;
  if (
    typeof window === "undefined" ||
    typeof document === "undefined" ||
    typeof window.addEventListener !== "function" ||
    !document.documentElement?.style
  ) {
    return {
      sync() {},
      getState: () => ({ kbOpen: false, height: 0, bottomInset: 0, offsetTop: 0, dialogMaxH: 0 }),
      destroy() {},
    };
  }

  const root = document.documentElement;
  const baseHeights = { portrait: 0, landscape: 0 };
  let kbOpen = false;
  /** @type {{ height: string, bottomInset: string, offsetTop: string, dialogMaxH: string, kbOpen: boolean | null }} */
  const lastWritten = {
    height: "",
    bottomInset: "",
    offsetTop: "",
    dialogMaxH: "",
    kbOpen: null,
  };

  /** @returns {"landscape" | "portrait"} */
  function orientationKey() {
    return (window.innerWidth || root.clientWidth || 0) > (window.innerHeight || root.clientHeight || 0)
      ? "landscape"
      : "portrait";
  }

  /**
   * @param {string} prop
   * @param {string} val
   * @param {"height" | "bottomInset" | "offsetTop" | "dialogMaxH"} cacheKey
   * @returns {void}
   */
  function setRootProp(prop, val, cacheKey) {
    if (lastWritten[cacheKey] === val) return;
    lastWritten[cacheKey] = val;
    root.style.setProperty(prop, val);
  }

  function computeAndApply() {
    const vv = window.visualViewport;
    const layoutH = window.innerHeight || root.clientHeight || (vv ? vv.height : 0);
    if (!layoutH) return;

    if (vv && vv.scale && vv.scale > 1.05) {
      // Ignore pinch-zoom gestures so overlays don't jump
      return;
    }

    const vvHeight = vv ? vv.height : layoutH;
    const vvOffsetTop = vv ? Math.max(0, vv.offsetTop) : 0;
    const orient = orientationKey();
    const editableFocused = _isEditableElement(document.activeElement);

    // Maintain orientation-aware baseline height: track genuine window resizes (including
    // shrinking on desktop/split-screen) whenever the keyboard is closed and no input is focused,
    // while holding the pre-keyboard baseline once an input is focused or the keyboard is open.
    if (!kbOpen && !editableFocused && Math.abs(layoutH - vvHeight) <= 24) {
      baseHeights[orient] = layoutH;
    } else if (!baseHeights[orient] || layoutH > baseHeights[orient]) {
      baseHeights[orient] = layoutH;
    }

    const baselineH = Math.max(layoutH, baseHeights[orient] || layoutH);
    // Compute keyboard shrinkage from baseline height (NOT subtracting vv.offsetTop,
    // which fluctuates during iOS Safari scrolling/panning and caused pan-bounce!).
    const shrinkDelta = Math.max(0, Math.round(baselineH - vvHeight));
    const overlayDelta = Math.max(0, Math.round(layoutH - vvHeight));

    if (!kbOpen) {
      if (overlayDelta > 100 || (!isFinePointer() && editableFocused && shrinkDelta > 100)) {
        kbOpen = true;
      }
    } else if (shrinkDelta < 60 && overlayDelta < 60) {
      kbOpen = false;
    }

    // Bottom inset for position:fixed bottom overlays (0px on Android resizes-content
    // because layoutH already shrank; equals keyboard height on iOS Safari overlay keyboard).
    const rawBottomInset = Math.max(0, Math.round(layoutH - vvHeight - vvOffsetTop));
    const bottomInset = kbOpen ? rawBottomInset : 0;

    const compactViewport = kbOpen || vvHeight < 560;
    const dialogMaxH = Math.max(
      200,
      compactViewport ? Math.floor(vvHeight - 12) : Math.floor(vvHeight * 0.9),
    );

    const roundedH = Math.max(200, Math.round(vvHeight));
    const roundedOffsetTop = Math.round(vvOffsetTop);

    setRootProp("--tb-vv-height", `${roundedH}px`, "height");
    setRootProp("--tb-vv-bottom-inset", `${bottomInset}px`, "bottomInset");
    setRootProp("--tb-vv-offset-top", `${roundedOffsetTop}px`, "offsetTop");
    setRootProp("--tb-dialog-max-h", `${dialogMaxH}px`, "dialogMaxH");

    if (lastWritten.kbOpen !== kbOpen) {
      lastWritten.kbOpen = kbOpen;
      if (kbOpen) root.setAttribute("data-kb-open", "true");
      else root.removeAttribute("data-kb-open");
    }

    // Keep open <dialog> elements synchronized with data-kb-open for backwards-compatible selectors
    const openDialogs = document.querySelectorAll("dialog.tb-dialog[open], dialog.modal[open]");
    for (const dlg of openDialogs) {
      if (kbOpen) dlg.setAttribute("data-kb-open", "true");
      else dlg.removeAttribute("data-kb-open");
    }
  }

  const sync = rafThrottle(computeAndApply);

  /** @type {ReturnType<typeof setTimeout> | null} */
  let focusTimer = null;
  const onFocusChange = () => {
    sync();
    if (focusTimer !== null) clearTimeout(focusTimer);
    // iOS Safari often finishes keyboard animation ~220-300ms after focusin/focusout
    focusTimer = setTimeout(sync, 260);
  };

  const onOrientationChange = () => {
    baseHeights.portrait = 0;
    baseHeights.landscape = 0;
    sync();
  };

  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", sync);
    window.visualViewport.addEventListener("scroll", sync);
  }
  window.addEventListener("resize", sync);
  window.addEventListener("orientationchange", onOrientationChange);
  document.addEventListener("focusin", onFocusChange);
  document.addEventListener("focusout", onFocusChange);

  computeAndApply();

  _viewportController = {
    sync: computeAndApply,
    getState: () => ({
      kbOpen,
      height: Number.parseInt(lastWritten.height, 10) || 0,
      bottomInset: Number.parseInt(lastWritten.bottomInset, 10) || 0,
      offsetTop: Number.parseInt(lastWritten.offsetTop, 10) || 0,
      dialogMaxH: Number.parseInt(lastWritten.dialogMaxH, 10) || 0,
    }),
    destroy() {
      sync.cancel();
      if (focusTimer !== null) clearTimeout(focusTimer);
      if (window.visualViewport) {
        window.visualViewport.removeEventListener("resize", sync);
        window.visualViewport.removeEventListener("scroll", sync);
      }
      window.removeEventListener("resize", sync);
      window.removeEventListener("orientationchange", onOrientationChange);
      document.removeEventListener("focusin", onFocusChange);
      document.removeEventListener("focusout", onFocusChange);
      _viewportController = null;
    },
  };

  return _viewportController;
}
