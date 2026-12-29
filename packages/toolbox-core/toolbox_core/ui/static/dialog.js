/* Personal Toolbox Shared UI Chassis — D7 Dialogs, Confirm, Shortcuts & Invoker Polyfill */

import { tbIcon } from "./icons.js";

const _backdropWired = new WeakSet();
let _commandPolyfillInstalled = false;
let _viewportSyncInstalled = false;

function syncDialogViewport(dialog) {
  if (!dialog || !dialog.open || typeof window === "undefined") return;
  const vv = window.visualViewport;
  if (!vv) return;
  if (vv.scale && vv.scale > 1.05) return;
  const layoutH = window.innerHeight || document.documentElement.clientHeight || vv.height;
  const kbInset = Math.max(0, Math.round(layoutH - vv.height - vv.offsetTop));
  const kbOpen = kbInset > 40;
  const compactViewport = kbOpen || vv.height < 560;
  const maxH = Math.max(
    200,
    compactViewport ? Math.floor(vv.height - 12) : Math.floor(vv.height * 0.9),
  );
  dialog.style.setProperty("--tb-dialog-max-h", `${maxH}px`);
  if (kbOpen) {
    dialog.style.setProperty("--tb-vv-bottom-inset", `${kbInset}px`);
    dialog.setAttribute("data-kb-open", "true");
  } else {
    dialog.style.removeProperty("--tb-vv-bottom-inset");
    dialog.removeAttribute("data-kb-open");
  }
}

function clearDialogViewport(dialog) {
  if (!dialog) return;
  dialog.style.removeProperty("--tb-dialog-max-h");
  dialog.style.removeProperty("--tb-vv-bottom-inset");
  dialog.removeAttribute("data-kb-open");
}

function installDialogViewportSync() {
  if (_viewportSyncInstalled || typeof window === "undefined" || !window.visualViewport) return;
  _viewportSyncInstalled = true;
  const syncAll = () => {
    const openDialogs = document.querySelectorAll("dialog.tb-dialog[open], dialog.modal[open]");
    for (const dlg of openDialogs) {
      syncDialogViewport(dlg);
    }
  };
  window.visualViewport.addEventListener("resize", syncAll);
  window.visualViewport.addEventListener("scroll", syncAll);
}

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
 * Safari fallback for <dialog closedby="any"> using pointerdown + pointerup outside-bounds
 * so dragging a text selection onto the backdrop never accidentally closes the dialog.
 */
export function attachBackdropDismiss(dialog) {
  if (!dialog || _backdropWired.has(dialog)) return;
  _backdropWired.add(dialog);

  dialog.addEventListener("close", () => {
    clearDialogViewport(dialog);
    queueMicrotask(() => {
      dialog.returnValue = "";
    });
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

/** Open a <dialog> as a modal with closedby="any", Safari fallback, and reset returnValue. */
export function openDialog(dialog) {
  if (!dialog) return;
  if (!dialog.hasAttribute("closedby")) {
    dialog.setAttribute("closedby", "any");
  }
  attachBackdropDismiss(dialog);
  installDialogViewportSync();
  dialog.removeAttribute("data-closing");
  dialog.returnValue = "";
  if (!dialog.open) {
    dialog.showModal();
  }
  syncDialogViewport(dialog);
}

/** Close a <dialog> with smooth fallback exit animation and clean returnValue reset. */
export function closeDialog(dialog, returnValue = "") {
  if (!dialog || !dialog.open) return;

  const supportsOverlayTransition =
    typeof CSS !== "undefined" &&
    typeof CSS.supports === "function" &&
    CSS.supports("transition-behavior", "allow-discrete") &&
    CSS.supports("overlay", "auto");

  if (supportsOverlayTransition) {
    dialog.close(returnValue);
    return;
  }

  dialog.setAttribute("data-closing", "true");
  const animations = typeof dialog.getAnimations === "function" ? dialog.getAnimations() : [];
  if (animations.length === 0) {
    dialog.removeAttribute("data-closing");
    dialog.close(returnValue);
    return;
  }

  Promise.allSettled(animations.map((a) => a.finished)).then(() => {
    dialog.removeAttribute("data-closing");
    if (dialog.open) dialog.close(returnValue);
  });
}

/**
 * Progressive polyfill for declarative `commandfor` + `command` buttons
 * (Baseline Newly Available Dec 2025; fallback for older browsers).
 */
export function installCommandPolyfill() {
  if (_commandPolyfillInstalled || typeof document === "undefined") return;
  _commandPolyfillInstalled = true;

  if (typeof HTMLButtonElement !== "undefined" && "commandForElement" in HTMLButtonElement.prototype) {
    return;
  }

  document.addEventListener("click", (e) => {
    if (e.defaultPrevented) return;
    const btn = e.target?.closest?.("button[commandfor][command]");
    if (!btn) return;
    const targetId = btn.getAttribute("commandfor");
    const cmd = btn.getAttribute("command");
    if (!targetId || !cmd) return;
    const target = document.getElementById(targetId);
    if (!target) return;

    if (cmd === "show-modal" && typeof target.showModal === "function") {
      openDialog(target);
    } else if ((cmd === "close" || cmd === "request-close") && typeof target.close === "function") {
      closeDialog(target, btn.value || "cancel");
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
 */
export function confirmDialog({
  title = "Confirm action",
  message = "",
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  danger = false,
  dialog = null,
} = {}) {
  let dlg = dialog || document.getElementById("tb-confirm-dialog");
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

  const titleEl = dlg.querySelector("#tb-confirm-dialog-title, .tb-dialog-title, .modal-title");
  if (titleEl) titleEl.textContent = title;

  const msgEl = dlg.querySelector("[data-tb-confirm-message], .tb-dialog-body p, .modal-body p");
  if (msgEl) msgEl.textContent = message;

  const cancelBtn = dlg.querySelector("[data-tb-confirm-cancel], button[value='cancel']:not(.btn-icon)");
  if (cancelBtn) {
    const span = cancelBtn.querySelector("span");
    if (span) span.textContent = cancelLabel;
    else cancelBtn.textContent = cancelLabel;
    cancelBtn.setAttribute("autofocus", "");
  }

  const okBtn = dlg.querySelector("[data-tb-confirm-ok], button[value='confirm']");
  if (okBtn) {
    okBtn.classList.toggle("btn-danger", Boolean(danger));
    okBtn.classList.toggle("btn-primary", !danger);
    const span = okBtn.querySelector("span");
    if (span) span.textContent = confirmLabel;
    else okBtn.textContent = confirmLabel;
  }

  return new Promise((resolve) => {
    const onClose = () => {
      dlg.removeEventListener("close", onClose);
      const accepted = dlg.returnValue === "confirm";
      dlg.returnValue = "";
      resolve(accepted);
    };
    dlg.addEventListener("close", onClose);
    openDialog(dlg);
    if (cancelBtn) cancelBtn.focus();
  });
}

function isEditableTarget(target) {
  if (!target) return false;
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  if (target.isContentEditable) return true;
  return false;
}

/**
 * Mount/bind the canonical Keyboard Shortcuts dialog (<dialog closedby="any">) and
 * global `?` shortcut (strictly guarded by appShell?.hidden and dialog:modal).
 */
export function initShortcutsDialog({
  shortcuts = [],
  dialog = null,
  appShell = null,
  trigger = null,
  title = "Keyboard Shortcuts",
} = {}) {
  let dlg = dialog || document.getElementById("shortcuts-dialog");
  if (!dlg) {
    dlg = document.createElement("dialog");
    dlg.id = "shortcuts-dialog";
    dlg.className = "tb-dialog tb-dialog-sm";
    dlg.setAttribute("closedby", "any");
    dlg.setAttribute("aria-labelledby", "shortcuts-dialog-title");
    document.body.append(dlg);
  }
  if (!dlg.querySelector(".shortcuts-list")) {
    dlg.classList.add("tb-dialog", "tb-dialog-sm");
    if (!dlg.hasAttribute("closedby")) dlg.setAttribute("closedby", "any");
    if (!dlg.hasAttribute("aria-labelledby")) {
      dlg.setAttribute("aria-labelledby", "shortcuts-dialog-title");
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
    dlg.replaceChildren(shell);
  }

  function renderShortcuts(items) {
    const list = dlg.querySelector(".shortcuts-list");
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
  attachBackdropDismiss(dlg);

  const onTriggerClick = () => openDialog(dlg);
  if (trigger) trigger.addEventListener("click", onTriggerClick);

  const onKeydown = (e) => {
    if (e.key !== "?" || e.ctrlKey || e.metaKey || e.altKey) return;
    if (appShell?.hidden) return;
    if (document.querySelector("dialog:modal")) return;
    if (isEditableTarget(e.target)) return;
    e.preventDefault();
    openDialog(dlg);
  };
  document.addEventListener("keydown", onKeydown);

  return {
    dialog: dlg,
    open: () => openDialog(dlg),
    close: () => closeDialog(dlg),
    setShortcuts: renderShortcuts,
    destroy() {
      document.removeEventListener("keydown", onKeydown);
      if (trigger) trigger.removeEventListener("click", onTriggerClick);
    },
  };
}

installCommandPolyfill();
installDialogViewportSync();
