/* Personal Toolbox Shared UI Chassis — D7 Dialogs, Confirm, Shortcuts & Invoker Polyfill */

import { tbIcon } from "./icons.js";
import {
  animateExit,
  canTransitionTopLayerExit,
  focusIfFinePointer,
  initViewportSync,
} from "./motion.js";

/**
 * @typedef {object} OpenDialogOptions
 * @property {string | HTMLElement | null} [initialFocus]
 */

/**
 * @typedef {object} ConfirmDialogOptions
 * @property {string} [title]
 * @property {string} [message]
 * @property {string} [confirmLabel]
 * @property {string} [cancelLabel]
 * @property {boolean} [danger]
 * @property {HTMLDialogElement | null} [dialog]
 */

/**
 * @typedef {object} ShortcutItem
 * @property {string} [description]
 * @property {string} [label]
 * @property {readonly string[]} [keys]
 * @property {string} [key]
 */

/**
 * @typedef {object} InitShortcutsDialogOptions
 * @property {readonly ShortcutItem[]} [shortcuts]
 * @property {HTMLDialogElement | null} [dialog]
 * @property {HTMLElement | null} [appShell]
 * @property {HTMLElement | null} [trigger]
 * @property {string} [title]
 */

/**
 * @typedef {object} ShortcutsDialogController
 * @property {HTMLDialogElement} dialog
 * @property {() => void} open
 * @property {() => void} close
 * @property {(items: readonly ShortcutItem[]) => void} setShortcuts
 * @property {() => void} destroy
 */

/** @type {WeakSet<HTMLDialogElement>} */
const _backdropWired = new WeakSet();
let _commandPolyfillInstalled = false;

/**
 * @param {PointerEvent} event
 * @param {HTMLDialogElement} dialog
 * @returns {boolean}
 */
function isOutsideDialog(event, dialog) {
  const rect = dialog.getBoundingClientRect();
  return (
    event.clientX < rect.left ||
    event.clientX > rect.right ||
    event.clientY < rect.top ||
    event.clientY > rect.bottom
  );
}

/**
 * Safari/Firefox dialog dismiss & smooth exit wiring:
 * - Intercepts `cancel` (Esc / closedby light-dismiss) and `<form method="dialog">` submits
 *   when native top-layer exit transitions are unsupported so exit animations play smoothly.
 * - Provides Safari pointerdown + pointerup outside-bounds fallback for `<dialog closedby="any">`
 *   so dragging a text selection onto the backdrop never accidentally closes the dialog.
 *
 * @param {HTMLDialogElement | null | undefined} dialog
 * @returns {void}
 */
export function attachBackdropDismiss(dialog) {
  if (!dialog || _backdropWired.has(dialog)) return;
  _backdropWired.add(dialog);

  dialog.addEventListener("close", () => {
    dialog.removeAttribute("data-kb-open");
    dialog.removeAttribute("data-closing");
    // Reset stale returnValue in a macrotask (never queueMicrotask): browsers run a
    // microtask checkpoint between native event listeners, which would wipe returnValue
    // before subsequent `close` listeners (e.g., confirm/delete handlers) read it.
    setTimeout(() => {
      if (!dialog.open) dialog.returnValue = "";
    }, 0);
  });

  dialog.addEventListener("cancel", (e) => {
    if (!e.cancelable || canTransitionTopLayerExit()) return;
    e.preventDefault();
    closeDialog(dialog, "cancel");
  });

  dialog.addEventListener("submit", (e) => {
    const form = /** @type {HTMLFormElement | null} */ (e.target);
    if (
      !form ||
      String(form.getAttribute?.("method") || "").toLowerCase() !== "dialog" ||
      canTransitionTopLayerExit()
    ) {
      return;
    }
    e.preventDefault();
    const submitEv = /** @type {SubmitEvent} */ (e);
    const submitter = /** @type {HTMLButtonElement | null} */ (submitEv.submitter);
    const val = submitter?.value ?? "";
    closeDialog(dialog, val);
  });

  if ("closedBy" in HTMLDialogElement.prototype) return;

  let downOutside = false;
  dialog.addEventListener("pointerdown", (e) => {
    downOutside = e.target === dialog && isOutsideDialog(e, dialog);
  });
  dialog.addEventListener("pointerup", (e) => {
    if (downOutside && e.target === dialog && isOutsideDialog(e, dialog)) {
      closeDialog(dialog, "cancel");
    }
    downOutside = false;
  });
}

/**
 * Open a <dialog> as a modal with closedby="any", Safari/Firefox exit & backdrop wiring,
 * visual-viewport keyboard sync, and optional pointer-aware initial focus.
 *
 * @param {HTMLDialogElement | null | undefined} dialog
 * @param {OpenDialogOptions} [options]
 * @returns {void}
 */
/**
 * Synchronously dismiss any open auto-dismiss popovers (overflow menus, suite switcher)
 * so they never linger behind a newly opened modal dialog.
 * @returns {void}
 */
function dismissOpenMenusForModal() {
  if (typeof document === "undefined") return;
  const openMenus = /** @type {NodeListOf<HTMLElement & { hidePopover?: () => void }>} */ (
    document.querySelectorAll('.tb-action-menu, .suite-popover')
  );
  for (const pop of openMenus) {
    let isOpen = pop.classList.contains(":popover-open");
    if (!isOpen) {
      try {
        isOpen = pop.matches(":popover-open");
      } catch {
        isOpen = false;
      }
    }
    if (!isOpen) continue;
    pop.setAttribute("data-instant-close", "true");
    if (typeof pop.hidePopover === "function") {
      try {
        pop.hidePopover();
      } catch {
        // ignore
      }
    }
    pop.classList.remove(":popover-open");
  }
}

export function openDialog(dialog, { initialFocus = null } = {}) {
  if (!dialog) return;
  dismissOpenMenusForModal();
  if (!dialog.hasAttribute("closedby")) {
    dialog.setAttribute("closedby", "any");
  }
  attachBackdropDismiss(dialog);
  const vp = initViewportSync();
  dialog.removeAttribute("data-closing");
  dialog.returnValue = "";
  if (!dialog.open) {
    dialog.showModal();
  }
  vp.sync();

  if (initialFocus) {
    const target =
      typeof initialFocus === "string"
        ? /** @type {HTMLElement | null} */ (dialog.querySelector(initialFocus))
        : initialFocus;
    if (target) focusIfFinePointer(target);
  }
}

/**
 * Close a <dialog> with smooth fallback exit animation and clean returnValue reset.
 * @param {HTMLDialogElement | null | undefined} dialog
 * @param {string} [returnValue=""]
 * @returns {void}
 */
export function closeDialog(dialog, returnValue = "") {
  if (!dialog || !dialog.open) return;

  if (canTransitionTopLayerExit()) {
    dialog.close(returnValue);
    return;
  }

  animateExit(
    dialog,
    () => {
      if (dialog.open) dialog.close(returnValue);
    },
    { attr: "data-closing", timeoutMs: 320 },
  );
}

/**
 * Progressive polyfill for declarative `commandfor` + `command` buttons
 * (Baseline Newly Available Dec 2025; fallback for older browsers).
 * @returns {void}
 */
export function installCommandPolyfill() {
  if (_commandPolyfillInstalled || typeof document === "undefined") return;
  _commandPolyfillInstalled = true;

  if (typeof HTMLButtonElement !== "undefined" && "commandForElement" in HTMLButtonElement.prototype) {
    return;
  }

  document.addEventListener("click", (e) => {
    if (e.defaultPrevented) return;
    const rawTarget = /** @type {Element | null} */ (e.target);
    const btn = /** @type {HTMLButtonElement | null} */ (
      rawTarget?.closest?.("button[commandfor][command]") ?? null
    );
    if (!btn) return;
    const targetId = btn.getAttribute("commandfor");
    const cmd = btn.getAttribute("command");
    if (!targetId || !cmd) return;
    const target = /** @type {(HTMLElement & { showModal?: () => void, close?: (v?: string) => void, togglePopover?: () => void, showPopover?: () => void, hidePopover?: () => void }) | null} */ (
      document.getElementById(targetId)
    );
    if (!target) return;

    if (cmd === "show-modal" && typeof target.showModal === "function") {
      openDialog(/** @type {HTMLDialogElement} */ (target));
    } else if ((cmd === "close" || cmd === "request-close") && typeof target.close === "function") {
      closeDialog(/** @type {HTMLDialogElement} */ (target), btn.value || "cancel");
    } else if (cmd === "toggle-popover" && typeof target.togglePopover === "function") {
      target.togglePopover();
    } else if (cmd === "show-popover" && typeof target.showPopover === "function") {
      target.showPopover();
    } else if (cmd === "hide-popover" && typeof target.hidePopover === "function") {
      target.hidePopover();
    }
  });
}

/**
 * Canonical confirmation dialog replacing forbidden window.confirm().
 * Enforces Cancel autofocus, closedby="any", Tier 1 SVG close button, and clean returnValue reset.
 *
 * @param {ConfirmDialogOptions} [options]
 * @returns {Promise<boolean>}
 */
export function confirmDialog({
  title = "Confirm action",
  message = "",
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  danger = false,
  dialog = null,
} = {}) {
  let dlg = /** @type {HTMLDialogElement | null} */ (
    dialog || document.getElementById("tb-confirm-dialog")
  );
  if (!dlg) {
    dlg = document.createElement("dialog");
    dlg.id = "tb-confirm-dialog";
    dlg.className = "tb-dialog tb-dialog-sm";
    dlg.setAttribute("closedby", "any");
    dlg.setAttribute("aria-labelledby", "tb-confirm-dialog-title");

    const form = document.createElement("form");
    form.method = "dialog";
    form.className = "tb-dialog-shell";
    form.setAttribute("autocomplete", "off");

    const head = document.createElement("div");
    head.className = "tb-dialog-head";

    const heading = document.createElement("h2");
    heading.id = "tb-confirm-dialog-title";
    heading.className = "tb-dialog-title";

    const closeBtn = document.createElement("button");
    closeBtn.type = "submit";
    closeBtn.value = "cancel";
    closeBtn.className = "btn-icon";
    closeBtn.setAttribute("aria-label", "Close dialog");
    closeBtn.append(tbIcon("close"));

    head.append(heading, closeBtn);

    const body = document.createElement("div");
    body.className = "tb-dialog-body";
    const msgEl = document.createElement("p");
    msgEl.className = "muted";
    msgEl.dataset.tbConfirmMessage = "true";
    body.append(msgEl);

    const foot = document.createElement("div");
    foot.className = "tb-dialog-foot";

    const cancelBtn = document.createElement("button");
    cancelBtn.type = "submit";
    cancelBtn.value = "cancel";
    cancelBtn.className = "btn btn-ghost";
    cancelBtn.setAttribute("autofocus", "");
    cancelBtn.dataset.tbConfirmCancel = "true";
    const cancelSpan = document.createElement("span");
    cancelBtn.append(cancelSpan);

    const okBtn = document.createElement("button");
    okBtn.type = "submit";
    okBtn.value = "confirm";
    okBtn.className = "btn btn-primary";
    okBtn.dataset.tbConfirmOk = "true";
    const okSpan = document.createElement("span");
    okBtn.append(okSpan);

    foot.append(cancelBtn, okBtn);
    form.append(head, body, foot);
    dlg.append(form);
    document.body.append(dlg);
  }

  const activeDlg = dlg;

  const titleEl = activeDlg.querySelector("#tb-confirm-dialog-title, .tb-dialog-title, .modal-title");
  if (titleEl) titleEl.textContent = title;

  const msgEl = activeDlg.querySelector("[data-tb-confirm-message], .tb-dialog-body p, .modal-body p");
  if (msgEl) msgEl.textContent = message;

  const cancelBtn = /** @type {HTMLButtonElement | null} */ (
    activeDlg.querySelector("[data-tb-confirm-cancel], button[value='cancel']:not(.btn-icon)")
  );
  if (cancelBtn) {
    const span = cancelBtn.querySelector("span");
    if (span) span.textContent = cancelLabel;
    else cancelBtn.textContent = cancelLabel;
    cancelBtn.setAttribute("autofocus", "");
  }

  const okBtn = activeDlg.querySelector("[data-tb-confirm-ok], button[value='confirm']");
  if (okBtn) {
    okBtn.classList.toggle("btn-danger", Boolean(danger));
    okBtn.classList.toggle("btn-primary", !danger);
    const span = okBtn.querySelector("span");
    if (span) span.textContent = confirmLabel;
    else okBtn.textContent = confirmLabel;
  }

  return new Promise((resolve) => {
    const onClose = () => {
      activeDlg.removeEventListener("close", onClose);
      const accepted = activeDlg.returnValue === "confirm";
      activeDlg.returnValue = "";
      resolve(accepted);
    };
    activeDlg.addEventListener("close", onClose);
    openDialog(activeDlg);
    if (cancelBtn) {
      try {
        cancelBtn.focus({ preventScroll: true });
      } catch {
        cancelBtn.focus();
      }
    }
  });
}

/**
 * @param {EventTarget | null} target
 * @returns {boolean}
 */
function isEditableTarget(target) {
  if (!target) return false;
  const el = /** @type {HTMLElement} */ (target);
  const tag = el.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (el.isContentEditable) return true;
  return false;
}

/**
 * Mount/bind the canonical Keyboard Shortcuts dialog (<dialog closedby="any">) and
 * global `?` shortcut (strictly guarded by appShell?.hidden and dialog:modal).
 *
 * @param {InitShortcutsDialogOptions} [options]
 * @returns {ShortcutsDialogController}
 */
export function initShortcutsDialog({
  shortcuts = [],
  dialog = null,
  appShell = null,
  trigger = null,
  title = "Keyboard Shortcuts",
} = {}) {
  let dlg = /** @type {HTMLDialogElement | null} */ (
    dialog || document.getElementById("shortcuts-dialog")
  );
  if (!dlg) {
    dlg = document.createElement("dialog");
    dlg.id = "shortcuts-dialog";
    dlg.className = "tb-dialog tb-dialog-sm";
    dlg.setAttribute("closedby", "any");
    dlg.setAttribute("aria-labelledby", "shortcuts-dialog-title");
    document.body.append(dlg);
  }
  const activeDlg = dlg;

  if (!activeDlg.querySelector(".shortcuts-list")) {
    activeDlg.classList.add("tb-dialog", "tb-dialog-sm");
    if (!activeDlg.hasAttribute("closedby")) activeDlg.setAttribute("closedby", "any");
    if (!activeDlg.hasAttribute("aria-labelledby")) {
      activeDlg.setAttribute("aria-labelledby", "shortcuts-dialog-title");
    }

    const shell = document.createElement("form");
    shell.method = "dialog";
    shell.className = "tb-dialog-shell";
    shell.setAttribute("autocomplete", "off");

    const head = document.createElement("div");
    head.className = "tb-dialog-head";

    const h2 = document.createElement("h2");
    h2.id = "shortcuts-dialog-title";
    h2.className = "tb-dialog-title";
    h2.textContent = title;

    const closeBtn = document.createElement("button");
    closeBtn.type = "submit";
    closeBtn.value = "cancel";
    closeBtn.className = "btn-icon";
    closeBtn.setAttribute("aria-label", "Close keyboard shortcuts");
    closeBtn.append(tbIcon("close"));

    head.append(h2, closeBtn);

    const body = document.createElement("div");
    body.className = "tb-dialog-body";
    const list = document.createElement("ul");
    list.className = "shortcuts-list";
    body.append(list);

    const foot = document.createElement("div");
    foot.className = "tb-dialog-foot";
    const doneBtn = document.createElement("button");
    doneBtn.type = "submit";
    doneBtn.value = "cancel";
    doneBtn.className = "btn btn-secondary btn-sm";
    doneBtn.setAttribute("autofocus", "");
    const doneSpan = document.createElement("span");
    doneSpan.textContent = "Done";
    doneBtn.append(doneSpan);
    foot.append(doneBtn);

    shell.append(head, body, foot);
    activeDlg.replaceChildren(shell);
  }

  /**
   * @param {readonly ShortcutItem[]} items
   * @returns {void}
   */
  function renderShortcuts(items) {
    const list = activeDlg.querySelector(".shortcuts-list");
    if (!list) return;
    list.replaceChildren();
    for (const item of items) {
      const li = document.createElement("li");
      li.className = "shortcuts-item";
      const desc = document.createElement("span");
      desc.textContent = String(item.description || item.label || "");
      const keysWrap = document.createElement("span");
      keysWrap.className = "shortcuts-keys";
      const keys = Array.isArray(item.keys) ? item.keys : [item.key || ""];
      for (const k of keys) {
        if (!k) continue;
        const kbd = document.createElement("kbd");
        kbd.textContent = String(k);
        keysWrap.append(kbd);
      }
      li.append(desc, keysWrap);
      list.append(li);
    }
  }

  if (shortcuts.length > 0) renderShortcuts(shortcuts);
  attachBackdropDismiss(activeDlg);

  const onTriggerClick = () => openDialog(activeDlg);
  if (trigger) trigger.addEventListener("click", onTriggerClick);

  /** @param {KeyboardEvent} e */
  const onKeydown = (e) => {
    if (e.key !== "?" || e.ctrlKey || e.metaKey || e.altKey) return;
    if (appShell?.hidden) return;
    if (document.querySelector("dialog:modal")) return;
    if (isEditableTarget(e.target)) return;
    e.preventDefault();
    openDialog(activeDlg);
  };
  document.addEventListener("keydown", onKeydown);

  return {
    dialog: activeDlg,
    open: () => openDialog(activeDlg),
    close: () => closeDialog(activeDlg),
    setShortcuts: renderShortcuts,
    destroy() {
      document.removeEventListener("keydown", onKeydown);
      if (trigger) trigger.removeEventListener("click", onTriggerClick);
    },
  };
}

installCommandPolyfill();
initViewportSync();
