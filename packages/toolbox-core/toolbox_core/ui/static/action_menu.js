/* Personal Toolbox Shared UI Chassis — Card Action Footer & Anchored Overflow Menu */

import { tbIcon } from "./icons.js";
import { animateExit, canTransitionTopLayerExit, rafThrottle } from "./motion.js";
import { safeHttpUrl } from "./url.js";

/**
 * @typedef {object} ActionMenuItem
 * @property {string} [label]
 * @property {string} [icon]
 * @property {"default" | "accent" | "danger"} [tone]
 * @property {string} [href]
 * @property {string} [target]
 * @property {boolean} [disabled]
 * @property {boolean} [hidden]
 * @property {boolean} [divider]
 * @property {boolean} [checked]
 * @property {boolean} [keepOpen]
 * @property {"menuitem" | "menuitemcheckbox" | "menuitemradio"} [role]
 * @property {((event: Event) => any) | null} [onSelect]
 */

/**
 * @typedef {object} OpenActionMenuOptions
 * @property {string} [ariaLabel]
 * @property {boolean} [keyboard]
 * @property {"start" | "end"} [align]
 * @property {(() => void) | null} [onClose]
 */

/**
 * @typedef {object} CardPrimaryAction
 * @property {string} [label]
 * @property {string} [icon]
 * @property {"default" | "primary" | "ai" | "danger"} [variant]
 * @property {boolean} [active]
 * @property {boolean} [pressed]
 * @property {boolean} [disabled]
 * @property {boolean} [hidden]
 * @property {boolean} [loadable]
 * @property {string} [href]
 * @property {string} [target]
 * @property {string} [ariaLabel]
 * @property {string} [title]
 * @property {string} [className]
 * @property {Record<string, string>} [dataset]
 * @property {((event: Event, button: HTMLButtonElement) => any) | null} [onClick]
 */

/**
 * @typedef {object} CreateCardActionsOptions
 * @property {CardPrimaryAction[]} [primary]
 * @property {ActionMenuItem[] | (() => ActionMenuItem[])} [overflow]
 * @property {string} [ariaLabel]
 * @property {string} [moreLabel]
 * @property {string | Node | null} [meta]
 * @property {string} [className]
 */

/**
 * @typedef {object} CreateOverflowButtonOptions
 * @property {ActionMenuItem[] | (() => ActionMenuItem[])} items
 * @property {string} [ariaLabel]
 * @property {string} [title]
 * @property {"sm" | "md"} [size]
 * @property {string} [className]
 * @property {"start" | "end"} [align]
 */

/**
 * @typedef {CSSStyleDeclaration & { anchorName?: string, positionAnchor?: string }} ActionAnchoredStyle
 */

/**
 * @typedef {HTMLElement & {
 *   showPopover?: (options?: { source?: HTMLElement }) => void,
 *   hidePopover?: () => void,
 * }} ActionPopoverElement
 */

const HAS_NATIVE_POPOVER =
  typeof HTMLElement !== "undefined" && Object.hasOwn(HTMLElement.prototype, "popover");

const HAS_NATIVE_FOCUSGROUP =
  typeof HTMLElement !== "undefined" && "focusGroup" in HTMLElement.prototype;

const ANCHOR_TOKEN = "--tb-act-anchor";

/** @type {ActionPopoverElement | null} */
let _menuPopover = null;
/** @type {HTMLDivElement | null} */
let _menuList = null;
/** @type {HTMLElement | null} */
let _menuHost = null;
/** @type {HTMLElement | null} */
let _activeTrigger = null;
/** @type {HTMLElement | null} */
let _anchoredTrigger = null;
/** @type {string} */
let _anchoredPrevName = "";
/** @type {number | null} */
let _anchorReleaseTimer = null;
/** @type {HTMLElement | null} */
let _justDismissedTrigger = null;
/** @type {number | null} */
let _justDismissedTimer = null;
/** @type {"start" | "end"} */
let _activeAlign = "end";
/** @type {(() => void) | null} */
let _activeOnClose = null;
/** @type {boolean} */
let _enterFirstOnOpen = false;
/** @type {boolean} */
let _pointerActivating = false;
/** @type {boolean} */
let _globalListenersInstalled = false;
/** @type {MutationObserver | null} */
let _anchorObserver = null;

/**
 * Check whether the currently anchored trigger is still connected and visibly laid out.
 * @param {HTMLElement | null} trigger
 * @returns {boolean}
 */
function isTriggerVisible(trigger) {
  if (!trigger || !trigger.isConnected) return false;
  if (typeof trigger.getClientRects === "function") {
    const rects = trigger.getClientRects();
    if (!rects || rects.length === 0) return false;
    const r = rects[0];
    if (r.width === 0 && r.height === 0) return false;
  }
  return true;
}

/** @returns {void} */
function stopAnchorObserver() {
  if (_anchorObserver) {
    _anchorObserver.disconnect();
    _anchorObserver = null;
  }
}

/** @returns {void} */
function startAnchorObserver() {
  stopAnchorObserver();
  if (typeof MutationObserver === "undefined" || typeof document === "undefined" || !document.body) {
    return;
  }
  _anchorObserver = new MutationObserver(() => {
    if (!_menuPopover || !isPopoverOpen(_menuPopover)) {
      stopAnchorObserver();
      return;
    }
    if (!isTriggerVisible(_activeTrigger)) {
      closeActionMenu({ restoreFocus: false, immediate: true });
    }
  });
  _anchorObserver.observe(document.body, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: ["hidden", "style", "class"],
  });
}

/** @returns {boolean} */
function supportsPositionArea() {
  return (
    typeof CSS !== "undefined" &&
    typeof CSS.supports === "function" &&
    CSS.supports("position-area", "block-end")
  );
}

/**
 * @param {HTMLElement | null | undefined} el
 * @returns {boolean}
 */
function isPopoverOpen(el) {
  if (!el) return false;
  try {
    if (HAS_NATIVE_POPOVER && el.matches(":popover-open")) return true;
  } catch {
    // ignore
  }
  return el.classList.contains(":popover-open");
}

/**
 * Focus an element without forcing scroll jumps.
 * @param {HTMLElement | null | undefined} el
 * @returns {void}
 */
function focusSafe(el) {
  if (!el || typeof el.focus !== "function") return;
  try {
    el.focus({ preventScroll: true });
  } catch {
    el.focus();
  }
}

/**
 * Collect enabled interactive items inside the menu list.
 * @returns {HTMLElement[]}
 */
function getEnabledMenuItems() {
  if (!_menuList) return [];
  return Array.from(
    /** @type {NodeListOf<HTMLElement>} */ (_menuList.querySelectorAll("button, a[href]")),
  ).filter(
    (el) =>
      !(/** @type {HTMLButtonElement} */ (el).disabled) &&
      el.getAttribute("aria-disabled") !== "true" &&
      !el.hidden,
  );
}

/**
 * Compute viewport-clamped fixed coordinates when CSS Anchor Positioning is unavailable
 * or when hosted inside an open modal `<dialog>` (where Chromium offsets `position-area`).
 * @returns {void}
 */
function positionMenuFallback() {
  if (!_menuPopover || !_activeTrigger) return;
  const inDialog = _menuPopover.dataset.inDialog === "true";
  if (supportsPositionArea() && !inDialog) return;
  if (typeof window === "undefined") return;
  const triggerRect = _activeTrigger.getBoundingClientRect();
  const menuRect = _menuPopover.getBoundingClientRect();
  const menuW = Math.max(menuRect.width || 184, 160);
  const menuH = Math.max(menuRect.height || 120, 44);
  const pad = 8;
  const gap = 6;

  let left = _activeAlign === "start" ? triggerRect.left : triggerRect.right - menuW;
  left = Math.max(pad, Math.min(left, window.innerWidth - menuW - pad));

  let top = triggerRect.bottom + gap;
  if (top + menuH > window.innerHeight - pad && triggerRect.top - menuH - gap >= pad) {
    top = triggerRect.top - menuH - gap;
  } else {
    top = Math.max(pad, Math.min(top, window.innerHeight - menuH - pad));
  }

  _menuPopover.style.setProperty("--tb-act-menu-top", `${Math.round(top)}px`);
  _menuPopover.style.setProperty("--tb-act-menu-left", `${Math.round(left)}px`);
}

const _repositionOnViewportChange = rafThrottle(() => {
  if (_menuPopover && isPopoverOpen(_menuPopover)) {
    if (!isTriggerVisible(_activeTrigger)) {
      closeActionMenu({ restoreFocus: false, immediate: true });
      return;
    }
    positionMenuFallback();
  }
});

/**
 * Immediately restore any previously anchored trigger's `anchor-name`.
 * @returns {void}
 */
function releaseAnchoredTriggerNow() {
  if (_anchorReleaseTimer !== null && typeof window !== "undefined") {
    window.clearTimeout(_anchorReleaseTimer);
    _anchorReleaseTimer = null;
  }
  if (_anchoredTrigger) {
    const st = /** @type {ActionAnchoredStyle} */ (_anchoredTrigger.style);
    if (st.anchorName === ANCHOR_TOKEN) {
      st.anchorName = _anchoredPrevName;
    }
    _anchoredTrigger = null;
    _anchoredPrevName = "";
  }
}

/**
 * Release trigger anchor & expanded attributes after menu finishes closing.
 * Keeps `anchor-name` attached through the exit transition so the closing popover
 * never jumps to `(0, 0)` mid-fade.
 * @param {boolean} [restoreFocus=false]
 * @returns {void}
 */
function cleanupClosedState(restoreFocus = false, immediate = false) {
  stopAnchorObserver();
  const trigger = _activeTrigger;
  const onClose = _activeOnClose;
  _activeTrigger = null;
  _activeOnClose = null;
  _enterFirstOnOpen = false;
  if (trigger) {
    trigger.setAttribute("aria-expanded", "false");
    if (restoreFocus) {
      focusSafe(trigger);
    }
  }
  if (_anchoredTrigger) {
    if (!immediate && typeof window !== "undefined") {
      if (_anchorReleaseTimer !== null) window.clearTimeout(_anchorReleaseTimer);
      const closingTrigger = _anchoredTrigger;
      _anchorReleaseTimer = window.setTimeout(() => {
        _anchorReleaseTimer = null;
        if (_anchoredTrigger === closingTrigger && _activeTrigger !== closingTrigger) {
          releaseAnchoredTriggerNow();
        }
      }, 220);
    } else {
      releaseAnchoredTriggerNow();
    }
  }
  if (_menuPopover) {
    _menuPopover.removeAttribute("data-instant-close");
    delete _menuPopover.dataset.inDialog;
    if (
      typeof document !== "undefined" &&
      document.body &&
      _menuHost &&
      _menuHost !== document.body
    ) {
      document.body.append(_menuPopover);
      _menuHost = document.body;
    }
  }
  if (typeof onClose === "function") {
    onClose();
  }
}

/**
 * Close the active shared action menu if open.
 * @param {{ restoreFocus?: boolean, immediate?: boolean }} [opts]
 * @returns {void}
 */
export function closeActionMenu({ restoreFocus = false, immediate = false } = {}) {
  if (!_menuPopover || !isPopoverOpen(_menuPopover)) {
    cleanupClosedState(restoreFocus, immediate);
    return;
  }

  const finishHide = () => {
    if (!_menuPopover) return;
    if (immediate) {
      _menuPopover.setAttribute("data-instant-close", "true");
    }
    if (HAS_NATIVE_POPOVER && typeof _menuPopover.hidePopover === "function") {
      try {
        if (_menuPopover.matches(":popover-open")) {
          _menuPopover.hidePopover();
          if (immediate) cleanupClosedState(restoreFocus, true);
          return;
        }
      } catch {
        // fall through
      }
    }
    _menuPopover.classList.remove(":popover-open");
    cleanupClosedState(restoreFocus, immediate);
  };

  if (restoreFocus && _activeTrigger) {
    const t = _activeTrigger;
    focusSafe(t);
  }

  if (immediate || (canTransitionTopLayerExit() && HAS_NATIVE_POPOVER)) {
    finishHide();
    return;
  }

  animateExit(_menuPopover, finishHide, { attr: "data-closing", timeoutMs: 180 });
}

/**
 * Lazily create and wire the singleton `<div id="tb-action-menu" popover="auto">`.
 * @returns {{ popover: ActionPopoverElement, list: HTMLDivElement } | null}
 */
function ensureMenuSingleton() {
  if (typeof document === "undefined" || !document.body) return null;
  if (_menuPopover && _menuList && _menuPopover.isConnected) {
    return { popover: _menuPopover, list: _menuList };
  }

  const pop = /** @type {ActionPopoverElement} */ (document.createElement("div"));
  pop.id = "tb-action-menu";
  pop.className = "tb-action-menu no-print";
  pop.setAttribute("popover", "auto");

  // Nest focusgroup inside popover (Chromium drops focusgroup keyboard handling on [popover] itself)
  const list = document.createElement("div");
  list.className = "tb-action-menu-list";
  list.setAttribute("focusgroup", "menu nomemory");
  if (!HAS_NATIVE_FOCUSGROUP) {
    list.setAttribute("role", "menu");
  }
  pop.append(list);

  pop.addEventListener("toggle", (ev) => {
    const toggleEv = /** @type {ToggleEvent} */ (ev);
    if (toggleEv.newState === "open") {
      pop.removeAttribute("data-closing");
      pop.removeAttribute("data-instant-close");
      if (_activeTrigger) _activeTrigger.setAttribute("aria-expanded", "true");
      positionMenuFallback();
      startAnchorObserver();
      if (_enterFirstOnOpen) {
        _enterFirstOnOpen = false;
        const first = getEnabledMenuItems()[0];
        if (first) focusSafe(first);
      }
    } else {
      cleanupClosedState(false);
    }
  });

  // Pointer hover keeps roving focus in sync (without triggering :focus-visible ring)
  list.addEventListener("pointermove", (ev) => {
    if (typeof window !== "undefined" && !window.matchMedia?.("(hover: hover)")?.matches) return;
    const target = ev.target instanceof Element ? ev.target.closest("button, a[href]") : null;
    if (!(target instanceof HTMLElement) || !list.contains(target)) return;
    if (/** @type {HTMLButtonElement} */ (target).disabled || target.getAttribute("aria-disabled") === "true") {
      return;
    }
    if (document.activeElement !== target) {
      focusSafe(target);
    }
  });

  list.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      ev.preventDefault();
      ev.stopPropagation();
      closeActionMenu({ restoreFocus: true });
      return;
    }
    if (ev.key === "Tab") {
      closeActionMenu({ restoreFocus: false });
      return;
    }
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(ev.key)) return;
    // Let native focusgroup handle ArrowUp/ArrowDown when present; handle Home/End + fallback always
    if (HAS_NATIVE_FOCUSGROUP && (ev.key === "ArrowDown" || ev.key === "ArrowUp")) return;
    const items = getEnabledMenuItems();
    if (!items.length) return;
    const current = items.indexOf(/** @type {HTMLElement} */ (document.activeElement));
    let nextIdx = 0;
    if (ev.key === "Home") {
      nextIdx = 0;
    } else if (ev.key === "End") {
      nextIdx = items.length - 1;
    } else if (ev.key === "ArrowUp") {
      nextIdx = current <= 0 ? items.length - 1 : current - 1;
    } else {
      nextIdx = current < 0 || current >= items.length - 1 ? 0 : current + 1;
    }
    ev.preventDefault();
    ev.stopImmediatePropagation();
    focusSafe(items[nextIdx]);
  });

  if (!_globalListenersInstalled && typeof window !== "undefined") {
    _globalListenersInstalled = true;
    const onNavChange = () => {
      if (_menuPopover && isPopoverOpen(_menuPopover)) {
        closeActionMenu({ restoreFocus: false, immediate: true });
      }
    };
    window.addEventListener("hashchange", onNavChange);
    window.addEventListener("popstate", onNavChange);
    window.addEventListener("resize", _repositionOnViewportChange);
    window.addEventListener("scroll", _repositionOnViewportChange, true);

    // Native popover="auto" light-dismisses on pointerdown BEFORE the trigger's click fires.
    // Record the open trigger on pointerdown so clicking the same trigger toggles closed cleanly.
    document.addEventListener(
      "pointerdown",
      (ev) => {
        if (!_menuPopover || !isPopoverOpen(_menuPopover) || !_activeTrigger) return;
        const target = ev.target instanceof Node ? ev.target : null;
        if (target && _activeTrigger.contains(target)) {
          _justDismissedTrigger = _activeTrigger;
          if (_justDismissedTimer !== null) window.clearTimeout(_justDismissedTimer);
          _justDismissedTimer = window.setTimeout(() => {
            _justDismissedTrigger = null;
            _justDismissedTimer = null;
          }, 320);
        }
      },
      true,
    );

    document.addEventListener("focusin", (ev) => {
      if (!_menuPopover || !isPopoverOpen(_menuPopover)) return;
      const target = ev.target instanceof Node ? ev.target : null;
      if (!target) return;
      if (_menuPopover.contains(target) || (_activeTrigger && _activeTrigger.contains(target))) return;
      closeActionMenu({ restoreFocus: false });
    });

    if (!HAS_NATIVE_POPOVER) {
      document.addEventListener("click", (ev) => {
        if (!_menuPopover || !isPopoverOpen(_menuPopover)) return;
        const target = ev.target instanceof Node ? ev.target : null;
        if (target && (_menuPopover.contains(target) || (_activeTrigger && _activeTrigger.contains(target)))) {
          return;
        }
        closeActionMenu({ restoreFocus: false });
      });
      document.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape" && _menuPopover && isPopoverOpen(_menuPopover)) {
          ev.preventDefault();
          closeActionMenu({ restoreFocus: true });
        }
      });
    }
  }

  document.body.append(pop);
  _menuPopover = pop;
  _menuList = list;
  _menuHost = document.body;
  return { popover: pop, list };
}

/**
 * Filter hidden items and collapse leading, trailing, or consecutive dividers.
 * @param {ActionMenuItem[]} rawItems
 * @returns {ActionMenuItem[]}
 */
function normalizeMenuItems(rawItems) {
  /** @type {ActionMenuItem[]} */
  const out = [];
  for (const item of rawItems || []) {
    if (!item || item.hidden) continue;
    if (item.divider) {
      if (out.length === 0 || out[out.length - 1].divider) continue;
      out.push({ divider: true });
      continue;
    }
    if (!String(item.label || "").trim()) continue;
    out.push(item);
  }
  while (out.length > 0 && out[out.length - 1].divider) {
    out.pop();
  }
  return out;
}

/**
 * Open the shared singleton anchored overflow menu tethered to `triggerEl`.
 * Toggles closed if already open for the same trigger.
 *
 * @param {HTMLElement | null | undefined} triggerEl
 * @param {ActionMenuItem[]} rawItems
 * @param {OpenActionMenuOptions} [opts]
 * @returns {boolean} True if opened, false if toggled closed or no visible items.
 */
export function openActionMenu(triggerEl, rawItems, opts = {}) {
  if (!triggerEl) return false;

  // If native popover light-dismiss just closed this exact trigger on pointerdown, stay closed
  if (_justDismissedTrigger === triggerEl) {
    _justDismissedTrigger = null;
    if (_justDismissedTimer !== null && typeof window !== "undefined") {
      window.clearTimeout(_justDismissedTimer);
      _justDismissedTimer = null;
    }
    return false;
  }

  // Toggle closed if clicking the same active trigger
  if (_menuPopover && isPopoverOpen(_menuPopover) && _activeTrigger === triggerEl) {
    closeActionMenu({ restoreFocus: Boolean(opts.keyboard) });
    return false;
  }

  const items = normalizeMenuItems(rawItems);
  if (!items.length) {
    closeActionMenu({ restoreFocus: false });
    return false;
  }

  const singleton = ensureMenuSingleton();
  if (!singleton) return false;
  const { popover, list } = singleton;

  if (isPopoverOpen(popover)) {
    closeActionMenu({ restoreFocus: false });
  }

  const align = opts.align === "start" ? "start" : "end";
  _activeAlign = align;
  _activeTrigger = triggerEl;
  _activeOnClose = typeof opts.onClose === "function" ? opts.onClose : null;
  _enterFirstOnOpen = Boolean(opts.keyboard);

  popover.dataset.align = align;
  const label =
    String(opts.ariaLabel || "").trim() ||
    String(triggerEl.getAttribute("aria-label") || "").trim() ||
    "Actions";
  list.setAttribute("aria-label", label);

  const nodes = items.map((item) => {
    if (item.divider) {
      const hr = document.createElement("hr");
      hr.className = "tb-action-menu-sep";
      hr.setAttribute("aria-hidden", "true");
      return hr;
    }

    const safeLink = item.href ? safeHttpUrl(item.href, { allowRelative: true }) : "";
    const isLink = Boolean(safeLink) && !item.disabled;
    const el = isLink ? document.createElement("a") : document.createElement("button");
    el.className = "tb-action-menu-item";
    if (item.tone === "danger") el.classList.add("is-danger");
    else if (item.tone === "accent") el.classList.add("is-accent");

    if (isLink) {
      const a = /** @type {HTMLAnchorElement} */ (el);
      a.href = safeLink;
      if (item.target === "_blank") {
        a.target = "_blank";
        a.rel = "noopener noreferrer";
      }
    } else {
      const btn = /** @type {HTMLButtonElement} */ (el);
      btn.type = "button";
      if (item.disabled) {
        btn.disabled = true;
        btn.setAttribute("aria-disabled", "true");
      }
    }

    if (item.role === "menuitemcheckbox" || item.role === "menuitemradio") {
      el.setAttribute("role", item.role);
      el.setAttribute("aria-checked", String(Boolean(item.checked)));
    } else if (item.checked !== undefined) {
      el.setAttribute("role", "menuitemcheckbox");
      el.setAttribute("aria-checked", String(Boolean(item.checked)));
    } else if (!HAS_NATIVE_FOCUSGROUP) {
      el.setAttribute("role", "menuitem");
    }

    const txt = document.createElement("span");
    txt.className = "tb-action-menu-label";
    txt.textContent = String(item.label || "");
    el.append(txt);

    // Trailing icon slot keeps every label flush-left with zero blank leading gaps
    const trailingIcon =
      item.checked === true
        ? "check"
        : item.icon || (isLink && item.target === "_blank" ? "external" : "");
    if (trailingIcon) {
      const icoSlot = document.createElement("span");
      icoSlot.className = "tb-action-menu-ico";
      icoSlot.setAttribute("aria-hidden", "true");
      icoSlot.append(tbIcon(trailingIcon, "sm"));
      el.append(icoSlot);
    }

    el.addEventListener("pointerdown", () => {
      _pointerActivating = true;
    });

    el.addEventListener("click", (ev) => {
      const viaPointer = _pointerActivating;
      _pointerActivating = false;
      if (item.disabled) {
        ev.preventDefault();
        return;
      }
      if (!item.keepOpen) {
        closeActionMenu({ restoreFocus: !viaPointer && !isLink, immediate: true });
      }
      if (typeof item.onSelect === "function") {
        void item.onSelect(ev);
      }
    });

    return el;
  });

  list.replaceChildren(...nodes);

  // Mount inside an active modal <dialog> when triggered from inside one so it is never made inert
  const hostDialog =
    typeof triggerEl.closest === "function"
      ? /** @type {HTMLDialogElement | null} */ (triggerEl.closest("dialog[open]"))
      : null;
  if (hostDialog) {
    popover.dataset.inDialog = "true";
  } else {
    delete popover.dataset.inDialog;
  }
  const targetHost = hostDialog || document.body;
  if (targetHost && ((popover.parentNode && popover.parentNode !== targetHost) || _menuHost !== targetHost)) {
    targetHost.append(popover);
    _menuHost = targetHost;
  }

  // Release any lingering anchor from a previous fade-out before anchoring the new trigger
  releaseAnchoredTriggerNow();

  // Establish anchor pair dynamically (supports CSS Anchor Positioning even before ToggleEvent.source)
  const triggerStyle = /** @type {ActionAnchoredStyle} */ (triggerEl.style);
  const popStyle = /** @type {ActionAnchoredStyle} */ (popover.style);
  _anchoredTrigger = triggerEl;
  _anchoredPrevName = triggerStyle.anchorName || "";
  triggerStyle.anchorName = ANCHOR_TOKEN;
  popStyle.positionAnchor = ANCHOR_TOKEN;
  triggerEl.setAttribute("aria-haspopup", "menu");
  triggerEl.setAttribute("aria-expanded", "true");

  popover.removeAttribute("data-closing");
  popover.removeAttribute("data-instant-close");
  if (HAS_NATIVE_POPOVER && typeof popover.showPopover === "function") {
    try {
      try {
        popover.showPopover({ source: triggerEl });
      } catch {
        popover.showPopover();
      }
    } catch {
      popover.classList.add(":popover-open");
      positionMenuFallback();
      startAnchorObserver();
      if (_enterFirstOnOpen) {
        _enterFirstOnOpen = false;
        const first = getEnabledMenuItems()[0];
        if (first) focusSafe(first);
      }
    }
  } else {
    popover.classList.add(":popover-open");
    positionMenuFallback();
    startAnchorObserver();
    if (_enterFirstOnOpen) {
      _enterFirstOnOpen = false;
      const first = getEnabledMenuItems()[0];
      if (first) focusSafe(first);
    }
  }
  return true;
}

/**
 * Attach standard click + ArrowDown keyboard trigger behavior to an overflow `⋯` button.
 * @param {HTMLButtonElement} btn
 * @param {ActionMenuItem[] | (() => ActionMenuItem[])} itemsOrFn
 * @param {{ ariaLabel?: string, align?: "start" | "end" }} [opts]
 * @returns {HTMLButtonElement}
 */
function wireOverflowTrigger(btn, itemsOrFn, { ariaLabel = "More actions", align = "end" } = {}) {
  btn.setAttribute("aria-haspopup", "menu");
  btn.setAttribute("aria-expanded", "false");
  const resolveItems = () => (typeof itemsOrFn === "function" ? itemsOrFn() : itemsOrFn || []);

  btn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const isKeyboard = ev.detail === 0;
    openActionMenu(btn, resolveItems(), {
      ariaLabel,
      keyboard: isKeyboard,
      align,
    });
  });

  btn.addEventListener("keydown", (ev) => {
    if (ev.key !== "ArrowDown") return;
    ev.preventDefault();
    ev.stopPropagation();
    if (_menuPopover && isPopoverOpen(_menuPopover) && _activeTrigger === btn) {
      const first = getEnabledMenuItems()[0];
      if (first) focusSafe(first);
      return;
    }
    openActionMenu(btn, resolveItems(), {
      ariaLabel,
      keyboard: true,
      align,
    });
  });

  return btn;
}

/**
 * Build a compact `⋯` overflow trigger button for table cells, list rows, or card headers.
 * @param {CreateOverflowButtonOptions} options
 * @returns {HTMLButtonElement}
 */
export function createOverflowButton({
  items,
  ariaLabel = "More actions",
  title = "More actions",
  size = "sm",
  className = "",
  align = "end",
}) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = `btn-icon btn-icon-ghost tb-row-more-btn${className ? ` ${className}` : ""}`;
  btn.setAttribute("aria-label", ariaLabel);
  if (title) btn.title = title;
  btn.append(tbIcon("more", size));
  return wireOverflowTrigger(btn, items, { ariaLabel, align });
}

/**
 * Build a canonical flush `.tb-card-actions` hairline footer with left-aligned frequent
 * actions (1–3 max) and an optional right-pinned `⋯` overflow menu button.
 *
 * @param {CreateCardActionsOptions} [options]
 * @returns {HTMLDivElement}
 */
export function createCardActions({
  primary = [],
  overflow = [],
  ariaLabel = "Card actions",
  moreLabel = "More actions",
  meta = null,
  className = "",
} = {}) {
  const bar = document.createElement("div");
  bar.className = `tb-card-actions${className ? ` ${className}` : ""}`;
  bar.setAttribute("role", "group");
  bar.setAttribute("aria-label", ariaLabel);

  if (meta !== null && meta !== undefined && meta !== "") {
    const metaEl = document.createElement("span");
    metaEl.className = "tb-card-actions-meta";
    if (typeof meta === "string") metaEl.textContent = meta;
    else metaEl.append(meta);
    bar.append(metaEl);
  }

  for (const act of primary) {
    if (!act || act.hidden) continue;
    const safeLink = act.href ? safeHttpUrl(act.href, { allowRelative: true }) : "";
    const isLink = Boolean(safeLink) && !act.disabled;
    const labelText = String(act.label ?? "").trim();
    const isIconOnly = !labelText && Boolean(act.icon);
    const el = isLink ? document.createElement("a") : document.createElement("button");
    el.className = "tb-card-act";
    if (isIconOnly) el.classList.add("is-icon-only");
    if (act.variant === "primary") el.classList.add("is-primary");
    else if (act.variant === "ai") el.classList.add("is-ai");
    else if (act.variant === "danger") el.classList.add("is-danger");
    if (act.active) el.classList.add("is-active");
    if (act.loadable) el.classList.add("btn-loadable");
    if (act.className) {
      for (const cls of act.className.split(/\s+/).filter(Boolean)) {
        el.classList.add(cls);
      }
    }

    if (isLink) {
      const a = /** @type {HTMLAnchorElement} */ (el);
      a.href = safeLink;
      if (act.target === "_blank") {
        a.target = "_blank";
        a.rel = "noopener noreferrer";
      }
    } else {
      const btn = /** @type {HTMLButtonElement} */ (el);
      btn.type = "button";
      if (act.disabled) {
        btn.disabled = true;
        btn.setAttribute("aria-disabled", "true");
      }
      if (act.pressed !== undefined) {
        btn.setAttribute("aria-pressed", String(Boolean(act.pressed)));
      }
    }

    if (act.ariaLabel) el.setAttribute("aria-label", act.ariaLabel);
    else if (isIconOnly && act.title) el.setAttribute("aria-label", act.title);
    if (act.title) el.title = act.title;
    if (act.dataset) {
      for (const [k, v] of Object.entries(act.dataset)) {
        el.dataset[k] = v;
      }
    }

    const contentHost = act.loadable ? document.createElement("span") : el;
    if (act.loadable) contentHost.className = "btn-content";
    if (act.icon) contentHost.append(tbIcon(act.icon, "md"));
    if (labelText) {
      const span = document.createElement("span");
      span.textContent = labelText;
      contentHost.append(span);
    }
    if (act.loadable) {
      const spinner = document.createElement("progress");
      spinner.className = "tb-spinner tb-spinner-sm";
      spinner.setAttribute("aria-label", "Working");
      el.append(contentHost, spinner);
    }

    if (!isLink && typeof act.onClick === "function") {
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (/** @type {HTMLButtonElement} */ (el).disabled) return;
        void act.onClick?.(ev, /** @type {HTMLButtonElement} */ (el));
      });
    } else if (isLink) {
      el.addEventListener("click", (ev) => ev.stopPropagation());
    }

    bar.append(el);
  }

  const hasOverflow =
    typeof overflow === "function" ||
    (Array.isArray(overflow) && normalizeMenuItems(overflow).length > 0);
  if (hasOverflow) {
    const moreBtn = document.createElement("button");
    moreBtn.type = "button";
    moreBtn.className = "tb-card-act tb-card-act-more";
    moreBtn.setAttribute("aria-label", moreLabel);
    moreBtn.title = "More actions";
    moreBtn.append(tbIcon("more", "md"));
    wireOverflowTrigger(moreBtn, overflow, { ariaLabel: moreLabel, align: "end" });
    bar.append(moreBtn);
  }

  return bar;
}
