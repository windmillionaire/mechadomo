/* Shared DOM builders, icons, autofill guards, toasts, native dialogs, and label formatters. */

import {
  attachBackdropDismiss,
  closeDialog,
  confirmDialog,
  disableAutofill,
  openDialog,
  showToast as _coreShowToast,
  showUndoToast as _coreShowUndoToast,
  tbIcon,
} from "toolbox-ui";

const SKIP_AUTOFILL_INPUT_TYPES = new Set([
  "hidden",
  "submit",
  "button",
  "reset",
  "checkbox",
  "radio",
  "file",
  "range",
  "color",
]);

/** @param {string} id @returns {any} */
export const $ = (id) => document.getElementById(id);

export function isTypingTarget(target) {
  if (!target || !(target instanceof HTMLElement)) return false;
  return Boolean(target.closest("input, textarea, select, [contenteditable='true'], [contenteditable='']"));
}

export function makeUiIcon(kind, extraClass = "") {
  if (kind === "arrow-up") {
    return tbIcon("chevron-down", { className: ["ui-icon-rotate-180", extraClass].filter(Boolean).join(" ") });
  }
  if (kind === "arrow-down") {
    return tbIcon("chevron-down", { className: extraClass });
  }
  if (kind === "arrow-up-right") {
    return tbIcon("external", { className: extraClass });
  }
  return tbIcon(kind, { className: extraClass });
}

export function makeRobotIcon(size = 14) {
  return tbIcon("robot", size);
}

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "className") node.className = v;
    else if (k === "textContent") node.textContent = v;
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === "dataset") Object.assign(node.dataset, v);
    else if (k === "style" && typeof v === "object") {
      for (const [sk, sv] of Object.entries(v)) {
        if (sv === undefined || sv === null) continue;
        if (sk.startsWith("--")) node.style.setProperty(sk, String(sv));
        else node.style[sk] = sv;
      }
    }
    else if (v === true) node.setAttribute(k, "");
    else node.setAttribute(k, String(v));
  }
  const lowerTag = String(tag || "").toLowerCase();
  if ((lowerTag === "form" || lowerTag === "input" || lowerTag === "textarea") && !(attrs && attrs["data-auth-form"])) {
    const inputType = lowerTag === "input" ? String(attrs?.type || "text").toLowerCase() : "";
    if (lowerTag !== "input" || !SKIP_AUTOFILL_INPUT_TYPES.has(inputType)) {
      disableAutofill(node);
    }
  }
  for (const ch of children.flat()) {
    if (ch === null || ch === undefined || ch === false) continue;
    node.append(typeof ch === "string" ? document.createTextNode(ch) : ch);
  }
  return node;
}

export function makeDafPillContent(active = true) {
  return active ? [tbIcon("bookmark", "sm"), el("span", { textContent: "DAF" })] : [el("span", { textContent: "DAF" })];
}

export function setCountBadge(badgeEl, count, srSuffix = "") {
  if (!badgeEl) return;
  const n = Number(count || 0);
  if (n > 0) {
    const children = [el("span", { textContent: String(n) })];
    if (srSuffix) children.push(el("span", { className: "visually-hidden", textContent: srSuffix }));
    badgeEl.replaceChildren(...children);
    badgeEl.hidden = false;
  } else {
    badgeEl.replaceChildren(el("span", { textContent: "0" }));
    badgeEl.hidden = true;
  }
}

export function showToast(message, optsOrIsError = {}) {
  const opts =
    typeof optsOrIsError === "boolean"
      ? { tone: optsOrIsError ? "danger" : "accent", durationMs: optsOrIsError ? 5000 : 3500 }
      : optsOrIsError || {};
  const rawTone = opts.tone || "accent";
  const tone = rawTone === "info" ? "accent" : rawTone;
  const durationMs = opts.durationMs ?? 5000;
  if (typeof opts.onUndo === "function") {
    return _coreShowUndoToast(message, {
      undoLabel: opts.undoLabel || "Undo",
      onUndo: async () => {
        try {
          await opts.onUndo();
        } catch (err) {
          showToast(err?.message || "Undo failed.", true);
        }
      },
      durationMs,
      tone,
    });
  }
  return _coreShowToast(message, { durationMs, tone });
}

export function taxBucketLabel(tb) {
  return (
    {
      taxable: "Taxable",
      tax_deferred: "Tax-Deferred",
      tax_free: "Tax-Free",
    }[tb] || tb
  );
}

export function taxBucketPillClass(tb) {
  return (
    {
      taxable: "pill-warm",
      tax_deferred: "pill-info",
      tax_free: "pill-ok",
    }[tb] || ""
  );
}

export function titleCaseLabel(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  return s
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export function guardrailStatusLabel(status) {
  const key = String(status || "").trim().toLowerCase();
  return (
    {
      pass: "Pass",
      warn: "Warn",
      breach: "Breach",
    }[key] || titleCaseLabel(key)
  );
}

export function formatSourceTypeLabel(st) {
  const key = String(st || "").trim().toLowerCase();
  return (
    {
      csv: "CSV",
      pdf: "PDF",
      screenshot: "Screenshot",
      quick_paste: "Quick Paste",
      manual: "Manual",
      interim_rebalance: "Interim Rebalance",
    }[key] || titleCaseLabel(key)
  );
}

export function formatProposalTypeLabel(pt) {
  const key = String(pt || "").trim().toLowerCase();
  return (
    {
      update_targets: "Update Targets",
      update_policy: "Update Policy",
      classify_holding: "Classify Holding",
      create_whatif: "What-If Scenario",
      add_rebalance_action: "Add Trade",
      update_rebalance_action: "Update Trade",
      remove_rebalance_action: "Remove Trade",
    }[key] || titleCaseLabel(key)
  );
}

// ── Native Dialogs, Confirm & Prompt (Shared toolbox-ui D7) ───────────────────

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

export function promptAction({
  title = "Enter value",
  label = "Name",
  placeholder = "",
  defaultValue = "",
  confirmLabel = "Create",
  cancelLabel = "Cancel",
} = {}) {
  const dialog = /** @type {HTMLDialogElement | null} */ (document.getElementById("prompt-dialog"));
  if (!dialog) return Promise.resolve(null);
  attachBackdropDismiss(dialog);

  document.getElementById("prompt-dialog-title").textContent = title;
  document.getElementById("prompt-dialog-label").textContent = label;
  const input = /** @type {HTMLInputElement | null} */ (document.getElementById("prompt-dialog-input"));
  input.value = defaultValue;
  input.placeholder = placeholder;
  document.getElementById("prompt-dialog-cancel").textContent = cancelLabel;
  document.getElementById("prompt-dialog-ok").textContent = confirmLabel;

  return new Promise((resolve) => {
    dialog.addEventListener(
      "close",
      () => {
        const confirmed = dialog.returnValue === "confirm";
        const val = input.value;
        dialog.returnValue = "";
        resolve(confirmed ? val : null);
      },
      { once: true },
    );
    openDialog(dialog, { initialFocus: input });
    if (document.activeElement === input) {
      input.select();
    }
  });
}

export function wireDialogFallbacks() {
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-close-dialog]")).forEach((btn) => {
    btn.addEventListener("click", () => {
      const dlg = $(btn.dataset.closeDialog);
      if (dlg && dlg.open) {
        closeDialog(dlg, "");
      }
    });
  });

  document.querySelectorAll("dialog").forEach((dlg) => {
    attachBackdropDismiss(dlg);
  });
}
