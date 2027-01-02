/* Personal Toolbox Shared UI Chassis — D7 Autofill Suppression & 🤖 Autofill | Manual Pane */

import { closeDialog, openDialog } from "./dialog.js";
import { tbIcon } from "./icons.js";
import { focusIfFinePointer, swapPanel } from "./motion.js";

/**
 * @typedef {object} AutofillBuildRequestContext
 * @property {string} text
 * @property {File | null} file
 * @property {AbortSignal} signal
 */

/**
 * @typedef {object} AutofillExtractResultContext
 * @property {typeof flashAutofilled} flashAutofilled
 * @property {(message: string, opts?: { tone?: string }) => void} setStatus
 * @property {HTMLDialogElement} dialog
 */

/**
 * @typedef {object} AttachAutofillPaneOptions
 * @property {string} [endpoint]
 * @property {"autofill" | "manual" | string} [mode]
 * @property {((data: Record<string, any>, ctx: AutofillExtractResultContext) => Promise<HTMLElement[] | void> | HTMLElement[] | void) | null} [onExtracted]
 * @property {((err: unknown) => void) | null} [onError]
 * @property {((ctx: AutofillBuildRequestContext) => RequestInit) | null} [buildRequest]
 * @property {string} [extractFieldSelector]
 */

/**
 * @typedef {object} AutofillOpenOptions
 * @property {"autofill" | "manual" | string} [mode]
 */

/**
 * @typedef {object} AutofillPaneController
 * @property {(nextMode: "autofill" | "manual" | string, opts?: { animate?: boolean }) => void} setMode
 * @property {() => Promise<void>} [runExtract]
 * @property {(message: string, opts?: { tone?: string }) => void} [setStatus]
 * @property {() => void} clearAttachment
 * @property {(opts?: AutofillOpenOptions) => void} open
 * @property {() => void} close
 * @property {() => void} reset
 * @property {() => void} destroy
 */

export const AUTOFILL_ACCEPT =
  "image/png,image/jpeg,image/webp,image/gif,image/heic,image/heif,application/pdf,.png,.jpg,.jpeg,.webp,.gif,.heic,.heif,.pdf";

const ACCEPTED_EXT_RE = /\.(png|jpe?g|webp|gif|heic|heif|pdf)$/i;
const ACCEPTED_MIME_PREFIXES = ["image/", "application/pdf"];

/**
 * Apply mandatory Toolbox autofill-suppression attributes to inputs, textareas, or forms.
 * @template {Element | null | undefined} T
 * @param {T} el
 * @returns {T}
 */
export function disableAutofill(el) {
  if (!el) return el;
  const tag = String(el.tagName || "").toUpperCase();
  if (tag === "FORM") {
    if (el.getAttribute("data-auth-form") !== "true") {
      el.setAttribute("autocomplete", "off");
    }
    return el;
  }
  el.setAttribute("autocomplete", "off");
  el.setAttribute("data-1p-ignore", "true");
  el.setAttribute("data-lpignore", "true");
  el.setAttribute("data-bwignore", "true");
  el.setAttribute("data-form-type", "other");
  return el;
}

/**
 * Briefly flash newly autofilled form controls so the user sees what AI populated.
 * @param {Element | readonly (Element | null | undefined)[] | null | undefined} elements
 * @returns {void}
 */
export function flashAutofilled(elements) {
  const rawList = Array.isArray(elements) ? elements : [elements];
  /** @type {Element[]} */
  const list = [];
  for (const el of rawList) {
    if (el && el.classList) list.push(el);
  }
  if (list.length === 0) return;
  for (const el of list) {
    el.classList.remove("tb-autofilled");
  }
  const applyFlash = () => {
    for (const el of list) {
      el.classList.add("tb-autofilled");
    }
    window.setTimeout(() => {
      for (const el of list) {
        el.classList.remove("tb-autofilled");
      }
    }, 1200);
  };
  if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
    window.requestAnimationFrame(applyFlash);
  } else {
    applyFlash();
  }
}

/**
 * @param {File | null | undefined} file
 * @returns {boolean}
 */
function isAcceptedFile(file) {
  if (!file) return false;
  const mime = String(file.type || "").toLowerCase();
  if (ACCEPTED_MIME_PREFIXES.some((p) => mime.startsWith(p))) return true;
  return ACCEPTED_EXT_RE.test(String(file.name || ""));
}

/**
 * Attach the canonical [ 🤖 Autofill | Manual ] controller to a <dialog>.
 * - Add flows default to "autofill"; Edit flows default to "manual".
 * - Accepts pasted text/URL + clipboard screenshot/photo/PDF + drag-and-drop + file picker.
 * - Uses AbortController (cancels on re-submit or dialog close).
 * - Populates Manual fields, flashes them, announces status, and hands off to Manual for review.
 *
 * @param {HTMLDialogElement | null | undefined} dialog
 * @param {AttachAutofillPaneOptions} [options]
 * @returns {AutofillPaneController}
 */
export function attachAutofillPane(
  dialog,
  {
    endpoint = "",
    mode = "autofill",
    onExtracted = null,
    onError = null,
    buildRequest = null,
    extractFieldSelector = "input:not([type='hidden']):not([type='file']), textarea, select",
  } = {},
) {
  if (!dialog) {
    return {
      setMode() {},
      open() {},
      close() {},
      clearAttachment() {},
      reset() {},
      destroy() {},
    };
  }

  const dlg = dialog;

  let currentMode = mode === "manual" ? "manual" : "autofill";
  /** @type {File | null} */
  let attachedFile = null;
  /** @type {AbortController | null} */
  let activeAbort = null;

  const segButtons = () =>
    /** @type {HTMLElement[]} */ (Array.from(dlg.querySelectorAll("[data-autofill-mode]")));
  const panes = () =>
    /** @type {HTMLElement[]} */ (Array.from(dlg.querySelectorAll("[data-pane]")));
  const paneActions = () =>
    /** @type {HTMLElement[]} */ (Array.from(dlg.querySelectorAll("[data-pane-action]")));
  const textInput = () =>
    /** @type {HTMLTextAreaElement | HTMLInputElement | null} */ (
      dlg.querySelector("[data-autofill-text]")
    );
  const fileInput = () =>
    /** @type {HTMLInputElement | null} */ (dlg.querySelector("[data-autofill-file]"));
  const dropzone = () =>
    /** @type {HTMLElement | null} */ (dlg.querySelector(".autofill-dropzone, .tb-dropzone"));
  const chipSlot = () =>
    /** @type {HTMLElement | null} */ (dlg.querySelector("[data-autofill-chip-slot]"));
  const statusEl = () =>
    /** @type {HTMLElement | null} */ (dlg.querySelector("[data-autofill-status]"));
  const extractBtn = () =>
    /** @type {HTMLElement | null} */ (dlg.querySelector("[data-autofill-submit]"));

  /**
   * @param {string} message
   * @param {{ tone?: string }} [opts]
   * @returns {void}
   */
  function setStatus(message, { tone = "ok" } = {}) {
    const el = statusEl();
    if (!el) return;
    if (!message) {
      el.hidden = true;
      el.textContent = "";
      return;
    }
    el.dataset.tone = tone;
    el.textContent = String(message);
    el.hidden = false;
  }

  /** @returns {void} */
  function renderChip() {
    const slot = chipSlot();
    if (!slot) return;
    slot.replaceChildren();
    if (!attachedFile) {
      slot.hidden = true;
      return;
    }
    const chip = document.createElement("span");
    chip.className = "autofill-preview-chip";
    const nameSpan = document.createElement("span");
    nameSpan.className = "truncate";
    const kb = Math.max(1, Math.round((attachedFile.size || 0) / 1024));
    nameSpan.textContent = `${attachedFile.name || "attachment"} (${kb} KB)`;

    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "btn-chip-close btn-icon-danger";
    removeBtn.setAttribute("aria-label", `Remove ${attachedFile.name || "attachment"}`);
    removeBtn.append(tbIcon("close", "sm"));
    removeBtn.addEventListener("click", () => clearAttachment());

    chip.append(nameSpan, removeBtn);
    slot.append(chip);
    slot.hidden = false;
  }

  /**
   * @param {File | null | undefined} file
   * @returns {void}
   */
  function setAttachment(file) {
    if (!file) return;
    if (!isAcceptedFile(file)) {
      setStatus("Unsupported file. Use an image or PDF.", { tone: "danger" });
      return;
    }
    attachedFile = file;
    renderChip();
    setStatus("");
  }

  /** @returns {void} */
  function clearAttachment() {
    attachedFile = null;
    const fi = fileInput();
    if (fi) fi.value = "";
    renderChip();
  }

  /**
   * @param {string} nextMode
   * @param {{ animate?: boolean, keepStatus?: boolean }} [opts]
   * @returns {void}
   */
  function setMode(nextMode, { animate = true, keepStatus = false } = {}) {
    const prevMode = currentMode;
    currentMode = nextMode === "manual" ? "manual" : "autofill";
    if (!keepStatus && prevMode !== currentMode && statusEl()?.dataset.tone === "danger") {
      setStatus("");
    }
    const apply = () => {
      for (const btn of segButtons()) {
        btn.setAttribute("aria-pressed", String(btn.dataset.autofillMode === currentMode));
      }
      for (const pane of panes()) {
        pane.hidden = pane.dataset.pane !== currentMode;
      }
      for (const act of paneActions()) {
        act.hidden = act.dataset.paneAction !== currentMode;
      }
    };
    if (!animate) {
      apply();
      return;
    }
    const body = /** @type {HTMLElement} */ (
      dlg.querySelector(".tb-dialog-body, .modal-body") || dlg
    );
    swapPanel(body, apply, { lockHeight: true });
  }

  /** @returns {Promise<void>} */
  async function runExtract() {
    const rawText = String(textInput()?.value || "").trim();
    if (!rawText && !attachedFile) {
      setStatus("Paste text or attach an image or PDF first.", { tone: "danger" });
      textInput()?.focus();
      return;
    }
    if (!endpoint) {
      setStatus("No extraction endpoint configured.", { tone: "danger" });
      return;
    }

    if (activeAbort) activeAbort.abort();
    activeAbort = new AbortController();

    const btn = extractBtn();
    if (btn) {
      btn.dataset.loading = "true";
      btn.setAttribute("aria-busy", "true");
      btn.setAttribute("aria-disabled", "true");
    }
    setStatus("");

    try {
      /** @type {RequestInit} */
      let fetchOpts;
      if (typeof buildRequest === "function") {
        fetchOpts = buildRequest({ text: rawText, file: attachedFile, signal: activeAbort.signal });
      } else if (attachedFile) {
        const fd = new FormData();
        if (rawText) fd.append("text", rawText);
        fd.append("file", attachedFile);
        fetchOpts = {
          method: "POST",
          credentials: "same-origin",
          body: fd,
          signal: activeAbort.signal,
        };
      } else {
        fetchOpts = {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: rawText }),
          signal: activeAbort.signal,
        };
      }

      const resp = await fetch(endpoint, fetchOpts);
      /** @type {Record<string, any>} */
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || data.error || `Extraction failed (${resp.status})`);
      }

      /** @type {HTMLElement[]} */
      let filledControls = [];
      if (typeof onExtracted === "function") {
        const returned = await onExtracted(data, { flashAutofilled, setStatus, dialog: dlg });
        if (Array.isArray(returned)) filledControls = returned;
      }

      setMode("manual", { keepStatus: true });
      if (filledControls.length === 0) {
        const manualPane = dlg.querySelector('[data-pane="manual"]');
        if (manualPane) {
          const controls = /** @type {(HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement)[]} */ (
            Array.from(manualPane.querySelectorAll(extractFieldSelector))
          );
          filledControls = controls.filter((el) => String(el.value || "").trim().length > 0);
        }
      }
      if (filledControls.length > 0) {
        flashAutofilled(filledControls);
        const firstFilled = filledControls[0];
        if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
          window.requestAnimationFrame(() => focusIfFinePointer(firstFilled));
        } else {
          focusIfFinePointer(firstFilled);
        }
      }
      if (statusEl()?.hidden !== false) {
        const count = filledControls.length;
        setStatus(
          count > 0
            ? `Autofilled ${count} field${count === 1 ? "" : "s"} — review and save.`
            : "Extraction complete — review fields and save.",
          { tone: "ok" },
        );
      }
    } catch (err) {
      const errObj = /** @type {{ name?: string, message?: string } | null} */ (err);
      if (errObj?.name === "AbortError") return;
      const msg = errObj?.message || "Could not extract details.";
      setStatus(msg, { tone: "danger" });
      if (typeof onError === "function") onError(err);
    } finally {
      if (btn) {
        btn.dataset.loading = "false";
        btn.removeAttribute("aria-busy");
        btn.removeAttribute("aria-disabled");
      }
    }
  }

  /** @param {MouseEvent} e */
  const onClick = (e) => {
    const rawTarget = /** @type {Element | null} */ (e.target);
    const modeBtn = /** @type {HTMLElement | null} */ (
      rawTarget?.closest?.("[data-autofill-mode]") ?? null
    );
    if (modeBtn && dialog.contains(modeBtn)) {
      setMode(modeBtn.dataset.autofillMode || "autofill");
      return;
    }
    const subBtn = rawTarget?.closest?.("[data-autofill-submit]");
    if (subBtn && dialog.contains(subBtn)) {
      runExtract();
      return;
    }
    const pickBtn = rawTarget?.closest?.("[data-autofill-pick]");
    if (pickBtn && dialog.contains(pickBtn)) {
      fileInput()?.click();
    }
  };

  /** @param {ClipboardEvent} e */
  const onPaste = (e) => {
    if (currentMode !== "autofill") return;
    const items = e.clipboardData?.items;
    if (!items) return;
    for (const item of items) {
      if (item.kind === "file") {
        const file = item.getAsFile();
        if (file && isAcceptedFile(file)) {
          e.preventDefault();
          setAttachment(file);
          return;
        }
      }
    }
  };

  /** @param {Event} e */
  const onFileChange = (e) => {
    const target = /** @type {HTMLInputElement | null} */ (e.target);
    if (!target?.matches?.("[data-autofill-file]")) return;
    const file = target.files?.[0];
    if (file) setAttachment(file);
  };

  /** @param {DragEvent} e */
  const onDragOver = (e) => {
    const dz = dropzone();
    const target = /** @type {Node | null} */ (e.target);
    if (!dz || !dz.contains(target)) return;
    e.preventDefault();
    dz.classList.add("is-dragover");
  };

  /** @param {DragEvent} e */
  const onDragLeave = (e) => {
    const dz = dropzone();
    const target = /** @type {Node | null} */ (e.target);
    if (!dz || !dz.contains(target)) return;
    dz.classList.remove("is-dragover");
  };

  /** @param {DragEvent} e */
  const onDrop = (e) => {
    const dz = dropzone();
    const target = /** @type {Node | null} */ (e.target);
    if (!dz || !dz.contains(target)) return;
    e.preventDefault();
    dz.classList.remove("is-dragover");
    const file = e.dataTransfer?.files?.[0];
    if (file) setAttachment(file);
  };

  const onClose = () => {
    if (activeAbort) {
      activeAbort.abort();
      activeAbort = null;
    }
  };

  dialog.addEventListener("click", onClick);
  dialog.addEventListener("paste", onPaste);
  dialog.addEventListener("change", onFileChange);
  dialog.addEventListener("dragover", onDragOver);
  dialog.addEventListener("dragleave", onDragLeave);
  dialog.addEventListener("drop", onDrop);
  dialog.addEventListener("close", onClose);

  setMode(currentMode, { animate: false });

  return {
    setMode,
    runExtract,
    setStatus,
    clearAttachment,
    open({ mode: nextMode = "autofill" } = {}) {
      setStatus("");
      setMode(nextMode, { animate: false });
      openDialog(dialog);
    },
    close() {
      closeDialog(dialog);
    },
    reset() {
      const ti = textInput();
      if (ti) ti.value = "";
      clearAttachment();
      setStatus("");
    },
    destroy() {
      if (activeAbort) activeAbort.abort();
      dialog.removeEventListener("click", onClick);
      dialog.removeEventListener("paste", onPaste);
      dialog.removeEventListener("change", onFileChange);
      dialog.removeEventListener("dragover", onDragOver);
      dialog.removeEventListener("dragleave", onDragLeave);
      dialog.removeEventListener("drop", onDrop);
      dialog.removeEventListener("close", onClose);
    },
  };
}
