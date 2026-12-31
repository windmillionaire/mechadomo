/* Personal Toolbox Shared UI Chassis — Convenience Barrel, Primitives & Element Registration */

export * from "./icons.js";
export * from "./motion.js";
export * from "./suite.js";
export * from "./tz.js";
export * from "./push.js";
export * from "./share.js";
export * from "./settings.js";
export * from "./dialog.js";
export * from "./toast.js";
export * from "./autofill.js";
export * from "./advisor.js";
export * from "./markdown.js";
export * from "./url.js";
export * from "./auth.js";
export * from "./sample_banner.js";
export * from "./offline_queue.js";

import { registerAutofillModalElement } from "./autofill.js";
import { installCommandPolyfill } from "./dialog.js";
import { registerIconElement, tbIcon } from "./icons.js";
import { copyText } from "./markdown.js";
import { initViewportSync } from "./motion.js";
import { watchToolboxServiceWorkerUpdates } from "./offline_queue.js";
import { registerSampleBannerElement } from "./sample_banner.js";
import { registerSettingsModalElement } from "./settings.js";
import { registerSuiteMenuElement } from "./suite.js";
import { ariaNotify, registerToastHostElement } from "./toast.js";

/* ===== CORE-1: Print-Section Isolator ===== */

/** @type {(() => void) | null} */
let _activePrintCleanup = null;

/**
 * @typedef {object} PrintSectionOptions
 * @property {string} [title]
 * @property {number} [fallbackMs]
 */

/**
 * Isolate a single DOM section for clean printing via `body[data-tb-printing-section="true"]`,
 * invoke `window.print()`, and reliably restore DOM attributes on `afterprint`, print media
 * change, or a safe fallback timer.
 *
 * @param {string | Element | null | undefined} targetOrSelector
 * @param {PrintSectionOptions} [options]
 * @returns {boolean} True if the section was found and print was invoked.
 */
export function printSection(targetOrSelector, { title = "", fallbackMs = 60000 } = {}) {
  if (typeof document === "undefined" || typeof window === "undefined") return false;
  const target =
    typeof targetOrSelector === "string"
      ? document.querySelector(targetOrSelector)
      : targetOrSelector || null;
  if (!target || !document.body) return false;

  if (_activePrintCleanup) {
    _activePrintCleanup();
  }

  /** @type {Element[]} */
  const ancestors = [];
  let cur = target.parentElement;
  while (cur && cur !== document.body && cur !== document.documentElement) {
    ancestors.push(cur);
    cur = cur.parentElement;
  }

  const prevTitle = document.title;
  const customTitle = String(title || "").trim();
  if (customTitle) {
    document.title = customTitle;
  }

  document.body.setAttribute("data-tb-printing-section", "true");
  target.setAttribute("data-tb-print-target", "true");
  for (const el of ancestors) {
    el.setAttribute("data-tb-print-ancestor", "true");
  }

  let cleaned = false;
  /** @type {number | null} */
  let fallbackTimer = null;
  /** @type {MediaQueryList | null} */
  let mql = null;
  let sawPrintMedia = false;

  const cleanup = () => {
    if (cleaned) return;
    cleaned = true;
    if (_activePrintCleanup === cleanup) _activePrintCleanup = null;
    if (fallbackTimer !== null) {
      window.clearTimeout(fallbackTimer);
      fallbackTimer = null;
    }
    window.removeEventListener("afterprint", onAfterPrint);
    window.removeEventListener("pagehide", cleanup);
    if (mql) {
      if (typeof mql.removeEventListener === "function") {
        mql.removeEventListener("change", onMediaChange);
      } else if (typeof mql.removeListener === "function") {
        mql.removeListener(onMediaChange);
      }
      mql = null;
    }
    document.body?.removeAttribute("data-tb-printing-section");
    target.removeAttribute("data-tb-print-target");
    for (const el of ancestors) {
      el.removeAttribute("data-tb-print-ancestor");
    }
    if (customTitle) {
      document.title = prevTitle;
    }
  };

  const onAfterPrint = () => cleanup();

  /** @param {MediaQueryListEvent} ev */
  const onMediaChange = (ev) => {
    if (ev.matches) {
      sawPrintMedia = true;
    } else if (sawPrintMedia) {
      cleanup();
    }
  };

  _activePrintCleanup = cleanup;
  window.addEventListener("afterprint", onAfterPrint, { once: true });
  window.addEventListener("pagehide", cleanup, { once: true });

  if (typeof window.matchMedia === "function") {
    try {
      mql = window.matchMedia("print");
      if (mql.matches) sawPrintMedia = true;
      if (typeof mql.addEventListener === "function") {
        mql.addEventListener("change", onMediaChange);
      } else if (typeof mql.addListener === "function") {
        mql.addListener(onMediaChange);
      }
    } catch {
      mql = null;
    }
  }

  if (Number.isFinite(fallbackMs) && fallbackMs > 0) {
    fallbackTimer = window.setTimeout(cleanup, fallbackMs);
  }

  try {
    if (typeof window.print === "function") {
      window.print();
    } else {
      cleanup();
      return false;
    }
  } catch {
    cleanup();
    return false;
  }

  return true;
}

/* ===== CORE-2: Accessible Sortable Table Header Primitive ===== */

const _sortCollator =
  typeof Intl !== "undefined" && typeof Intl.Collator === "function"
    ? new Intl.Collator(undefined, { numeric: true, sensitivity: "base" })
    : null;

/**
 * @typedef {"ascending" | "descending"} SortDirection
 * @typedef {"text" | "number" | "date" | "boolean"} SortValueType
 */

/**
 * @typedef {object} SortRowsOptions
 * @property {number} [colIndex]
 * @property {string} [key]
 * @property {SortValueType | string} [type]
 * @property {SortDirection | string} [direction]
 * @property {((row: any) => any) | null} [getValue]
 */

/**
 * Extract a sortable raw value from a table cell or arbitrary row object.
 * @param {any} row
 * @param {SortRowsOptions} opts
 * @returns {any}
 */
function _extractSortRaw(row, opts) {
  if (typeof opts.getValue === "function") {
    return opts.getValue(row);
  }
  if (typeof opts.colIndex === "number" && row && row.cells) {
    const cell = row.cells[opts.colIndex];
    if (!cell) return null;
    if (cell.dataset && cell.dataset.sortValue !== undefined) return cell.dataset.sortValue;
    if (cell.dataset && cell.dataset.value !== undefined) return cell.dataset.value;
    const timeEl = typeof cell.querySelector === "function" ? cell.querySelector("time[datetime]") : null;
    if (timeEl) {
      const dt = timeEl.getAttribute("datetime");
      if (dt) return dt;
    }
    return String(cell.textContent || "").trim();
  }
  if (opts.key && row && typeof row === "object") {
    return row[opts.key];
  }
  return row;
}

/**
 * Parse a raw value into a comparable scalar (returning `null` for missing/empty values).
 * @param {any} raw
 * @param {string} type
 * @returns {number | string | null}
 */
function _normalizeSortValue(raw, type) {
  if (raw === null || raw === undefined) return null;
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (!trimmed) return null;
    if (type === "number") {
      const cleaned = trimmed.replace(/[$,%\s,]/g, "");
      if (!cleaned) return null;
      const num = Number(cleaned);
      return Number.isFinite(num) ? num : null;
    }
    if (type === "date") {
      const parsed = Date.parse(trimmed);
      return Number.isFinite(parsed) ? parsed : null;
    }
    if (type === "boolean") {
      const low = trimmed.toLowerCase();
      if (low === "true" || low === "1" || low === "yes") return 1;
      if (low === "false" || low === "0" || low === "no") return 0;
      return null;
    }
    return trimmed;
  }
  if (type === "number") {
    const num = Number(raw);
    return Number.isFinite(num) ? num : null;
  }
  if (type === "date") {
    if (raw instanceof Date) {
      const ms = raw.getTime();
      return Number.isFinite(ms) ? ms : null;
    }
    if (typeof raw === "number") return Number.isFinite(raw) ? raw : null;
    const parsed = Date.parse(String(raw));
    return Number.isFinite(parsed) ? parsed : null;
  }
  if (type === "boolean") {
    return raw ? 1 : 0;
  }
  return String(raw).trim() || null;
}

/**
 * Stably sort an array of DOM `<tr>` rows or plain JS objects without mutating the input array.
 * Missing/empty values always sort to the bottom regardless of direction.
 *
 * Accepts either `(rows, options)` or positional `(rows, colIndex, type, direction)`.
 *
 * @template T
 * @param {Iterable<T>} rows
 * @param {SortRowsOptions | number} optionsOrColIndex
 * @param {SortValueType | string} [type="text"]
 * @param {SortDirection | string} [direction="ascending"]
 * @returns {T[]}
 */
export function sortRows(rows, optionsOrColIndex, type = "text", direction = "ascending") {
  const list = Array.from(rows || []);
  if (list.length <= 1) return list;

  /** @type {SortRowsOptions} */
  const opts =
    typeof optionsOrColIndex === "number"
      ? { colIndex: optionsOrColIndex, type, direction }
      : optionsOrColIndex || {};

  const normType = String(opts.type || "text").trim().toLowerCase();
  const factor = String(opts.direction || "ascending").trim().toLowerCase() === "descending" ? -1 : 1;

  // Schwartzian decorate-sort-undecorate: read DOM/cell values once per row.
  const decorated = list.map((row, idx) => ({
    row,
    idx,
    val: _normalizeSortValue(_extractSortRaw(row, opts), normType),
  }));

  decorated.sort((a, b) => {
    const aMissing = a.val === null;
    const bMissing = b.val === null;
    if (aMissing && bMissing) return a.idx - b.idx;
    if (aMissing) return 1;
    if (bMissing) return -1;

    let cmp = 0;
    if (typeof a.val === "number" && typeof b.val === "number") {
      cmp = a.val - b.val;
    } else if (_sortCollator) {
      cmp = _sortCollator.compare(String(a.val), String(b.val));
    } else {
      cmp = String(a.val).localeCompare(String(b.val));
    }
    return cmp !== 0 ? factor * cmp : a.idx - b.idx;
  });

  return decorated.map((item) => item.row);
}

/**
 * @typedef {object} SortEventDetail
 * @property {string} key
 * @property {number} colIndex
 * @property {SortDirection} direction
 * @property {string} type
 * @property {HTMLTableCellElement} th
 * @property {HTMLButtonElement} button
 * @property {HTMLTableElement} table
 */

/**
 * @typedef {object} WireSortableTableOptions
 * @property {((detail: SortEventDetail) => void) | null} [onSort]
 * @property {boolean} [domSort]
 * @property {boolean} [announce]
 */

/**
 * @typedef {object} SortableTableController
 * @property {(keyOrIndex: string | number, direction?: SortDirection) => boolean} sortBy
 * @property {() => { key: string, colIndex: number, direction: SortDirection | "none" }} getState
 * @property {() => void} destroy
 */

/**
 * Progressively enhance a semantic `<table>` (or `.tb-table-wrapper` containing one) with
 * accessible `.tb-sort-btn` headers, `aria-sort="ascending|descending|none"`, SVG chevron
 * indicators via `tbIcon("chevron-down")`, in-place `<tr>` reordering (`moveBefore` with
 * `append` fallback), and `ariaNotify()` screen-reader announcements.
 *
 * @param {string | Element | null | undefined} tableOrSelector
 * @param {WireSortableTableOptions} [options]
 * @returns {SortableTableController}
 */
export function wireSortableTable(
  tableOrSelector,
  { onSort = null, domSort = undefined, announce = true } = {},
) {
  /** @type {SortableTableController} */
  const noop = {
    sortBy: () => false,
    getState: () => ({ key: "", colIndex: -1, direction: "none" }),
    destroy: () => {},
  };
  if (typeof document === "undefined") return noop;

  const rootEl =
    typeof tableOrSelector === "string"
      ? document.querySelector(tableOrSelector)
      : tableOrSelector || null;
  if (!rootEl) return noop;

  const table = /** @type {HTMLTableElement | null} */ (
    rootEl.tagName === "TABLE" ? rootEl : rootEl.querySelector("table")
  );
  if (!table || !table.tHead) return noop;

  const shouldDomSort = domSort !== undefined ? Boolean(domSort) : typeof onSort !== "function";
  const supportsCommandEvents =
    typeof HTMLButtonElement !== "undefined" && "commandForElement" in HTMLButtonElement.prototype;

  /**
   * @returns {HTMLButtonElement[]}
   */
  const getButtons = () =>
    Array.from(
      /** @type {NodeListOf<HTMLButtonElement>} */ (
        table.tHead.querySelectorAll('th > .tb-sort-btn, th > button[command="--sort"]')
      ),
    );

  // Ensure semantic attributes and SVG chevron icons on all sortable header buttons.
  const initButtons = () => {
    for (const btn of getButtons()) {
      if (!btn.classList.contains("tb-sort-btn")) btn.classList.add("tb-sort-btn");
      if (!btn.getAttribute("type")) btn.setAttribute("type", "button");
      if (!btn.hasAttribute("aria-description")) {
        btn.setAttribute("aria-description", "Sortable");
      }
      const th = btn.closest("th");
      if (th && !th.hasAttribute("aria-sort")) {
        th.setAttribute("aria-sort", "none");
      }
      const hasIcon = Boolean(btn.querySelector(".tb-sort-icon, tb-icon, svg"));
      if (!hasIcon) {
        btn.append(tbIcon("chevron-down", { size: "sm", className: "tb-sort-icon" }));
      }
    }
  };
  initButtons();

  /** @type {{ key: string, colIndex: number, direction: SortDirection | "none" }} */
  let currentState = { key: "", colIndex: -1, direction: "none" };

  /**
   * @param {HTMLButtonElement} button
   * @param {SortDirection} [forcedDirection]
   * @returns {boolean}
   */
  const activateButton = (button, forcedDirection) => {
    const th = /** @type {HTMLTableCellElement | null} */ (button.closest("th"));
    if (!th) return false;

    const currentSort = th.getAttribute("aria-sort");
    const defaultDir =
      (th.dataset.sortDefault || button.dataset.sortDefault || "ascending").toLowerCase() === "descending"
        ? "descending"
        : "ascending";
    /** @type {SortDirection} */
    const nextDir =
      forcedDirection === "ascending" || forcedDirection === "descending"
        ? forcedDirection
        : currentSort === "ascending"
          ? "descending"
          : currentSort === "descending"
            ? "ascending"
            : defaultDir;

    for (const otherBtn of getButtons()) {
      const otherTh = otherBtn.closest("th");
      if (otherTh && otherTh !== th) {
        otherTh.setAttribute("aria-sort", "none");
      }
    }
    th.setAttribute("aria-sort", nextDir);

    const colIndex = typeof th.cellIndex === "number" && th.cellIndex >= 0
      ? th.cellIndex
      : Array.from(th.parentElement?.children || []).indexOf(th);
    const key = button.dataset.sortKey || th.dataset.sortKey || String(colIndex);
    const colType = (
      th.dataset.sortType ||
      th.dataset.type ||
      button.dataset.sortType ||
      (th.classList.contains("num") ? "number" : "text")
    ).toLowerCase();

    currentState = { key, colIndex, direction: nextDir };

    if (shouldDomSort && table.tBodies && table.tBodies.length > 0) {
      const tbody = table.tBodies[0];
      const existingRows = Array.from(tbody.rows);
      const sorted = sortRows(existingRows, { colIndex, type: colType, direction: nextDir });
      const moveFn = /** @type {((node: Node, before: Node | null) => void) | undefined} */ (
        /** @type {any} */ (tbody).moveBefore
      );
      for (const row of sorted) {
        if (typeof moveFn === "function") {
          moveFn.call(tbody, row, null);
        } else {
          tbody.append(row);
        }
      }
    }

    if (typeof onSort === "function") {
      onSort({ key, colIndex, direction: nextDir, type: colType, th, button, table });
    }

    if (announce) {
      const label = (button.textContent || "").trim() || `column ${colIndex + 1}`;
      ariaNotify(`Sorted by ${label}, ${nextDir}`);
    }
    return true;
  };

  /** @param {Event} event */
  const onCommand = (event) => {
    const cmdEv = /** @type {Event & { command?: string, source?: Element | null }} */ (event);
    if (cmdEv.command !== "--sort" || !cmdEv.source) return;
    const btn = /** @type {HTMLButtonElement | null} */ (cmdEv.source.closest(".tb-sort-btn, button[command='--sort']"));
    if (!btn || !table.tHead?.contains(btn)) return;
    activateButton(btn);
  };

  /** @param {MouseEvent} event */
  const onClick = (event) => {
    const target = /** @type {Element | null} */ (event.target instanceof Element ? event.target : null);
    if (!target) return;
    const btn = /** @type {HTMLButtonElement | null} */ (target.closest(".tb-sort-btn, button[command='--sort']"));
    if (!btn || !table.tHead?.contains(btn)) return;
    // Avoid double-sorting when native Invoker Commands will also fire `command`.
    if (supportsCommandEvents && btn.getAttribute("command") === "--sort" && btn.getAttribute("commandfor")) {
      return;
    }
    activateButton(btn);
  };

  table.addEventListener("command", onCommand);
  table.tHead.addEventListener("click", onClick);

  return {
    sortBy(keyOrIndex, direction) {
      const buttons = getButtons();
      let targetBtn = null;
      if (typeof keyOrIndex === "number") {
        targetBtn =
          buttons.find((b) => {
            const th = b.closest("th");
            if (!th) return false;
            const idx = typeof th.cellIndex === "number" && th.cellIndex >= 0
              ? th.cellIndex
              : Array.from(th.parentElement?.children || []).indexOf(th);
            return idx === keyOrIndex;
          }) || null;
      } else {
        const needle = String(keyOrIndex);
        targetBtn =
          buttons.find((b) => {
            const th = b.closest("th");
            return b.dataset.sortKey === needle || th?.dataset.sortKey === needle;
          }) || null;
      }
      if (!targetBtn) return false;
      return activateButton(targetBtn, direction);
    },
    getState() {
      return { ...currentState };
    },
    destroy() {
      table.removeEventListener("command", onCommand);
      table.tHead?.removeEventListener("click", onClick);
    },
  };
}

/* ===== CORE-4: Copy-Chip Wiring Around copyText() with aria-live Feedback ===== */

/** @type {WeakMap<Element, number>} */
const _copyResetTimers = new WeakMap();
/** @type {HTMLSpanElement | null} */
let _copyLiveRegion = null;
let _lastCopyAnnouncement = "";

/**
 * Announce copy outcome via a dedicated polite `role="status"` / `aria-live="polite"` region
 * outside the button (with `\u00A0` deduping so VoiceOver re-announces repeated copies).
 * @param {string} message
 * @param {Element | null} [customStatus]
 * @returns {void}
 */
function _announceCopyStatus(message, customStatus = null) {
  if (typeof document === "undefined") return;
  let text = String(message || "").trim();
  if (!text) return;
  if (text === _lastCopyAnnouncement) text = `${text}\u00a0`;
  _lastCopyAnnouncement = text;

  if (customStatus) {
    customStatus.textContent = "";
    queueMicrotask(() => {
      customStatus.textContent = text;
    });
    return;
  }

  if (!_copyLiveRegion || !_copyLiveRegion.isConnected) {
    _copyLiveRegion = document.createElement("span");
    _copyLiveRegion.className = "visually-hidden";
    _copyLiveRegion.setAttribute("role", "status");
    _copyLiveRegion.setAttribute("aria-live", "polite");
    _copyLiveRegion.setAttribute("aria-atomic", "true");
    document.body?.append(_copyLiveRegion);
  }
  _copyLiveRegion.textContent = "";
  queueMicrotask(() => {
    if (_copyLiveRegion) _copyLiveRegion.textContent = text;
  });
}

/**
 * Resolve copyable string from a `.tb-copy-chip` / `[data-copy]` / `[command="--copy"]` button.
 * @param {HTMLButtonElement} button
 * @param {Element | null} [commandTarget]
 * @returns {string}
 */
function _resolveCopyPayload(button, commandTarget = null) {
  if (button.dataset.copy !== undefined && button.dataset.copy !== "") {
    return button.dataset.copy;
  }
  const targetRef = button.dataset.copyTarget || button.getAttribute("commandfor") || "";
  /** @type {Element | null} */
  let targetEl = commandTarget;
  if (!targetEl && targetRef && typeof document !== "undefined") {
    targetEl =
      targetRef.startsWith("#") || targetRef.startsWith(".") || targetRef.startsWith("[")
        ? document.querySelector(targetRef)
        : document.getElementById(targetRef);
  }
  if (targetEl) {
    if ("value" in targetEl && typeof /** @type {any} */ (targetEl).value === "string") {
      return /** @type {HTMLInputElement} */ (targetEl).value;
    }
    return String(targetEl.textContent || "").trim();
  }
  return String(button.textContent || "").trim();
}

/**
 * Swap a button's decorative copy/check SVG icon cleanly without altering its label or disabling it.
 * @param {HTMLButtonElement} button
 * @param {"copy" | "check"} iconName
 * @returns {void}
 */
function _setCopyChipIcon(button, iconName) {
  const existingTbIcon = button.querySelector("tb-icon");
  if (existingTbIcon) {
    existingTbIcon.setAttribute("name", iconName);
    return;
  }
  const existingSvg = button.querySelector("svg.ui-icon");
  const nextSvg = tbIcon(iconName, { size: "sm" });
  if (existingSvg && existingSvg.parentNode) {
    existingSvg.parentNode.replaceChild(nextSvg, existingSvg);
  } else {
    button.prepend(nextSvg);
  }
}

/**
 * @typedef {object} WireCopyButtonsOptions
 * @property {number} [resetMs]
 * @property {((text: string, button: HTMLButtonElement) => void) | null} [onCopied]
 * @property {((button: HTMLButtonElement) => void) | null} [onError]
 */

/**
 * Wire delegated copy-to-clipboard behavior on `.tb-copy-chip`, `[data-copy]`,
 * `[data-copy-target]`, and `[command="--copy"]` buttons inside `root`.
 * Wraps `copyText()`, swaps the SVG icon to `check`, never disables the button,
 * and emits polite `aria-live` status feedback outside the button.
 *
 * @param {Document | Element | null | undefined} [root]
 * @param {WireCopyButtonsOptions} [options]
 * @returns {{ destroy: () => void }}
 */
export function wireCopyButtons(
  root = typeof document !== "undefined" ? document : null,
  { resetMs = 1800, onCopied = null, onError = null } = {},
) {
  if (!root || typeof document === "undefined") {
    return { destroy: () => {} };
  }

  const supportsCommandEvents =
    typeof window !== "undefined" && "CommandEvent" in window;

  const SELECTOR = 'button.tb-copy-chip, button[data-copy], button[data-copy-target], button[command="--copy"]';

  // Ensure initial copy icon on declarative .tb-copy-chip buttons missing an icon.
  if (typeof root.querySelectorAll === "function") {
    for (const btn of /** @type {NodeListOf<HTMLButtonElement>} */ (root.querySelectorAll("button.tb-copy-chip"))) {
      if (!btn.getAttribute("type")) btn.setAttribute("type", "button");
      if (!btn.querySelector("svg, tb-icon")) {
        btn.prepend(tbIcon("copy", { size: "sm" }));
      }
    }
  }

  /**
   * @param {HTMLButtonElement} button
   * @param {Element | null} [commandTarget=null]
   * @returns {Promise<void>}
   */
  const handleCopy = async (button, commandTarget = null) => {
    const text = _resolveCopyPayload(button, commandTarget);
    if (!text) return;

    const prevTimer = _copyResetTimers.get(button);
    if (prevTimer !== undefined) {
      window.clearTimeout(prevTimer);
      _copyResetTimers.delete(button);
    }

    let ok = false;
    try {
      ok = await copyText(text);
    } catch {
      ok = false;
    }

    const siblingStatus =
      button.nextElementSibling &&
      (button.nextElementSibling.classList.contains("tb-copy-status") ||
        button.nextElementSibling.getAttribute("role") === "status")
        ? button.nextElementSibling
        : null;

    const label = button.dataset.copyLabel || button.getAttribute("aria-label") || "";

    if (ok) {
      button.removeAttribute("data-copy-failed");
      button.setAttribute("data-copied", "true");
      _setCopyChipIcon(button, "check");
      _announceCopyStatus(label ? `Copied ${label}` : "Copied", siblingStatus);
      if (typeof onCopied === "function") onCopied(text, button);
    } else {
      button.removeAttribute("data-copied");
      button.setAttribute("data-copy-failed", "true");
      _announceCopyStatus("Copy failed", siblingStatus);
      if (typeof onError === "function") onError(button);
    }

    const timer = window.setTimeout(() => {
      button.removeAttribute("data-copied");
      button.removeAttribute("data-copy-failed");
      _setCopyChipIcon(button, "copy");
      if (siblingStatus) siblingStatus.textContent = "";
      _copyResetTimers.delete(button);
    }, Math.max(200, Number(resetMs) || 1800));
    _copyResetTimers.set(button, timer);
  };

  /** @param {Event} event */
  const onCommand = (event) => {
    const cmdEv = /** @type {Event & { command?: string, source?: Element | null, target?: Element | null }} */ (
      event
    );
    if (cmdEv.command !== "--copy" || !cmdEv.source) return;
    const btn = /** @type {HTMLButtonElement | null} */ (cmdEv.source.closest(SELECTOR));
    if (!btn) return;
    if (root instanceof Element && !root.contains(btn)) return;
    void handleCopy(btn, cmdEv.target instanceof Element ? cmdEv.target : null);
  };

  /** @param {Event} event */
  const onClick = (event) => {
    if (event.defaultPrevented) return;
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    const btn = /** @type {HTMLButtonElement | null} */ (target.closest(SELECTOR));
    if (!btn) return;
    if (supportsCommandEvents && btn.getAttribute("command") === "--copy" && btn.getAttribute("commandfor")) {
      return;
    }
    void handleCopy(btn, null);
  };

  root.addEventListener("click", onClick);
  document.addEventListener("command", onCommand, true);

  return {
    destroy() {
      root.removeEventListener("click", onClick);
      document.removeEventListener("command", onCommand, true);
    },
  };
}

/** @type {boolean} */
let _tabFadesInitialized = false;

/**
 * Keep horizontal overflow edge fades on `.tabs-bar` / `.tb-tabs` accurate across
 * scroll, viewport resize, and split-pane layout changes (avoids Chromium's stale
 * scroll-driven timeline freeze when an overflowing tablist widens back to fit).
 * @returns {void}
 */
function initTabBarScrollFades() {
  if (_tabFadesInitialized) return;
  if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") return;
  _tabFadesInitialized = true;

  /** @type {WeakSet<Element>} */
  const wired = new WeakSet();
  /** @type {Set<HTMLElement>} */
  const tracked = new Set();

  /** @param {HTMLElement} el */
  const syncBar = (el) => {
    const maxScroll = Math.max(0, (el.scrollWidth || 0) - (el.clientWidth || 0));
    const sl = Math.abs(el.scrollLeft || 0);
    const hasStart = maxScroll > 2 && sl > 4;
    const hasEnd = maxScroll > 2 && maxScroll - sl > 4;
    if (hasStart) el.setAttribute("data-tb-fade-s", "true");
    else el.removeAttribute("data-tb-fade-s");
    if (hasEnd) el.setAttribute("data-tb-fade-e", "true");
    else el.removeAttribute("data-tb-fade-e");
  };

  /** @type {ResizeObserver | null} */
  const ro =
    typeof ResizeObserver === "function"
      ? new ResizeObserver((entries) => {
          for (const entry of entries) {
            if (entry.target instanceof HTMLElement) syncBar(entry.target);
          }
        })
      : null;

  /** @param {Element} node */
  const wireBar = (node) => {
    if (!(node instanceof HTMLElement) || wired.has(node)) return;
    wired.add(node);
    tracked.add(node);
    node.addEventListener("scroll", () => syncBar(node), { passive: true });
    node.addEventListener(
      "click",
      () => {
        if (typeof requestAnimationFrame === "function") {
          requestAnimationFrame(() => syncBar(node));
        } else {
          syncBar(node);
        }
      },
      { passive: true },
    );
    ro?.observe(node);
    syncBar(node);
  };

  const scan = () => {
    for (const el of document.querySelectorAll(".tabs-bar, .tb-tabs")) {
      wireBar(el);
    }
  };

  scan();
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", scan, { once: true });
  }
  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener(
      "resize",
      () => {
        for (const el of tracked) {
          if (el.isConnected) syncBar(el);
        }
      },
      { passive: true },
    );
  }
  if (typeof MutationObserver === "function" && document.documentElement) {
    const mo = new MutationObserver((mutations) => {
      for (const m of mutations) {
        for (const node of m.addedNodes) {
          if (!(node instanceof Element)) continue;
          if (node.matches?.(".tabs-bar, .tb-tabs")) wireBar(node);
          if (typeof node.querySelectorAll === "function") {
            for (const sub of node.querySelectorAll(".tabs-bar, .tb-tabs")) wireBar(sub);
          }
        }
      }
    });
    mo.observe(document.documentElement, { childList: true, subtree: true });
  }
}

/**
 * Register all shared Toolbox Light-DOM Custom Elements, command invoker polyfill,
 * visual-viewport keyboard sync, tab overflow fades, and passive Service Worker update prompt.
 * @returns {void}
 */
export function initToolboxUI() {
  registerIconElement();
  registerSuiteMenuElement();
  registerSampleBannerElement();
  registerSettingsModalElement();
  registerToastHostElement();
  registerAutofillModalElement();
  installCommandPolyfill();
  initViewportSync();
  initTabBarScrollFades();
  watchToolboxServiceWorkerUpdates();
}

initToolboxUI();
