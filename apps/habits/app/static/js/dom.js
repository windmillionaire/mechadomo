import {
  attachBackdropDismiss,
  confirmDialog,
  initShortcutsDialog,
  showToast as tbShowToast,
  tbIcon,
} from "toolbox-ui";

/** @param {string} id @returns {any} */
export const $ = (id) => document.getElementById(id);

export function setCountPill(el, count) {
  if (!el) return;
  const span = el.querySelector("span");
  if (span) span.textContent = String(count);
  else el.textContent = String(count);
}

export function setBtnLabel(btn, text, { icon = "" } = {}) {
  if (!btn) return;
  const span = document.createElement("span");
  span.textContent = String(text);
  if (icon) {
    btn.replaceChildren(tbIcon(icon), span);
  } else {
    btn.replaceChildren(span);
  }
}

export function isTypingTarget(el) {
  if (!el || !(el instanceof HTMLElement)) return false;
  return Boolean(el.closest("input, textarea, select, [contenteditable='true'], [contenteditable='']"));
}

export function showToast(message, /** @type {any} */ opts = {}) {
  const mapped = { ...opts };
  if (mapped.tone === "info") mapped.tone = "accent";
  if (typeof mapped.onUndo === "function" && !mapped.undoLabel) {
    mapped.undoLabel = "Undo";
  }
  return tbShowToast(message, mapped);
}

export function wireDialogs() {
  for (const dialog of /** @type {NodeListOf<HTMLDialogElement>} */ (
    document.querySelectorAll("dialog.tb-dialog")
  )) {
    attachBackdropDismiss(dialog);
  }
}

export function confirmAction({
  title = "Confirm action",
  body = "",
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  danger = false,
} = {}) {
  return confirmDialog({
    title,
    message: body,
    confirmLabel,
    cancelLabel,
    danger,
  });
}

export function syncSuiteMenu(suite = null, user = null) {
  const menu = $("suite-menu");
  if (menu && typeof menu.setSuite === "function") {
    menu.setSuite(suite, user);
  }
}

export function wireFocusShortcuts({ onTabIndex, onNewExperiment, focusSearch }) {
  const shortcutsCtl = initShortcutsDialog({
    appShell: $("app-shell"),
    title: "Keyboard Shortcuts",
    shortcuts: [
      { keys: ["Ctrl/Cmd", "."], description: "Toggle AI Advisor (or A)" },
      { keys: ["1", "2"], description: "Switch Experiments / Habits" },
      { keys: ["N"], description: "New Experiment / Habit" },
      { keys: ["/"], description: "Daily Check-In / focus chat" },
      { keys: [","], description: "Open Settings" },
      { keys: ["?"], description: "Show keyboard shortcuts" },
      { keys: ["Esc"], description: "Close drawer or dialog" },
    ],
  });

  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (isTypingTarget(e.target)) return;
    if (document.querySelector("dialog:modal")) return;

    if (
      e.key === "?" ||
      (e.key === "/" && e.shiftKey) ||
      (e.code === "Slash" && e.shiftKey)
    ) {
      e.preventDefault();
      shortcutsCtl.open();
      return;
    }
    if ((e.key === "n" || e.key === "N") && typeof onNewExperiment === "function") {
      e.preventDefault();
      onNewExperiment();
      return;
    }
    if (e.key === "/" && !e.shiftKey && typeof focusSearch === "function") {
      e.preventDefault();
      focusSearch();
      return;
    }
    if (/^[1-2]$/.test(e.key) && typeof onTabIndex === "function") {
      e.preventDefault();
      onTabIndex(Number(e.key) - 1);
    }
  });

  return shortcutsCtl;
}
