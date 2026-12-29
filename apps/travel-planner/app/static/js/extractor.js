import {
  closeDialog,
  flashAutofilled,
  focusIfFinePointer,
  swapPanel,
} from "toolbox-ui";
import { apiJson } from "./api.js";
import { fillAttachmentSelect } from "./dom.js";
import {
  isExtractableFile,
  isExtractableUploadFilename,
  normalizeScreenshotFile,
  state,
} from "./state.js";

export function createScreenshotExtractor({
  dialog,
  prefix,
  primaryInputEl = null,
  attachSelectEl = null,
  snippetInputEl = null,
  snippetBtnEl = null,
  saveBtnEl = null,
  target,
  getStage,
  getTemplateType = null,
  getExistingTitle,
  onExtracted,
  onUploadsUpdated = null,
}) {
  const closeBtn = document.getElementById(`${prefix}-dialog-close`);
  const autofillModeBtn = document.getElementById(`${prefix}-mode-autofill-btn`);
  const manualModeBtn = document.getElementById(`${prefix}-mode-manual-btn`);
  const autofillPane = document.getElementById(`${prefix}-autofill-pane`);
  const manualPane = document.getElementById(`${prefix}-manual-pane`);
  const bannerEl = document.getElementById(`${prefix}-autofilled-banner`);

  const zone = document.getElementById(`${prefix}-extract-zone`);
  const previewChip = document.getElementById(`${prefix}-extract-preview-chip`);
  const thumb = document.getElementById(`${prefix}-extract-thumb`);
  const fileBadge = document.getElementById(`${prefix}-extract-file-badge`);
  const fileNameEl = document.getElementById(`${prefix}-extract-filename`);
  const clearFileBtn = document.getElementById(`${prefix}-extract-clear-file`);
  const browseBtn = document.getElementById(`${prefix}-extract-browse-btn`);
  const attachBtn = document.getElementById(`${prefix}-extract-attach-btn`);
  const fileEl = document.getElementById(`${prefix}-extract-file-input`);
  const loadingEl = document.getElementById(`${prefix}-extract-loading`);
  const statusEl = document.getElementById(`${prefix}-extract-status`);
  const errorEl = document.getElementById(`${prefix}-extract-error`);

  let mode = "autofill";
  let stagedFile = null;
  let abortCtrl = null;
  let previewUrl = "";
  let dragDepth = 0;

  function revokePreview() {
    if (previewUrl) {
      URL.revokeObjectURL(previewUrl);
      previewUrl = "";
    }
  }

  function clearStagedFile() {
    stagedFile = null;
    revokePreview();
    if (previewChip) previewChip.hidden = true;
    if (thumb) {
      thumb.hidden = true;
      thumb.removeAttribute("src");
    }
    if (fileBadge) fileBadge.hidden = true;
    if (fileNameEl) fileNameEl.textContent = "";
    if (fileEl) fileEl.value = "";
  }

  function stageFile(file) {
    clearStagedFile();
    if (!file) return;
    if (!isExtractableFile(file)) {
      errorEl.textContent = "Please choose or drop an image (PNG, JPEG, WebP, GIF, HEIC) or PDF.";
      errorEl.hidden = false;
      return;
    }
    errorEl.hidden = true;
    errorEl.textContent = "";
    stagedFile = file;
    const displayName = file.name || (file.type === "application/pdf" ? "confirmation.pdf" : "pasted-screenshot.png");
    if (fileNameEl) fileNameEl.textContent = displayName;
    if (file.type && file.type.startsWith("image/")) {
      previewUrl = URL.createObjectURL(file);
      if (thumb) {
        thumb.src = previewUrl;
        thumb.hidden = false;
      }
      if (fileBadge) fileBadge.hidden = true;
    } else {
      if (thumb) thumb.hidden = true;
      if (fileBadge) {
        fileBadge.textContent = displayName.toLowerCase().endsWith(".pdf") || file.type === "application/pdf" ? "PDF" : "IMG";
        fileBadge.hidden = false;
      }
    }
    if (previewChip) previewChip.hidden = false;
  }

  function showBanner(text, { tone = "ok" } = {}) {
    if (!bannerEl) return;
    bannerEl.textContent = text;
    bannerEl.dataset.tone = tone;
    bannerEl.hidden = !text;
  }

  function hideBanner() {
    if (!bannerEl) return;
    bannerEl.hidden = true;
    bannerEl.textContent = "";
    delete bannerEl.dataset.tone;
  }

  function setMode(nextMode, { focus = false } = {}) {
    mode = nextMode === "manual" ? "manual" : "autofill";
    const isAutofill = mode === "autofill";
    const apply = () => {
      if (autofillPane) autofillPane.hidden = !isAutofill;
      if (manualPane) manualPane.hidden = isAutofill;
      if (snippetBtnEl) snippetBtnEl.hidden = !isAutofill;
      if (saveBtnEl) saveBtnEl.hidden = isAutofill;
      if (primaryInputEl) primaryInputEl.required = !isAutofill;
      if (autofillModeBtn) {
        autofillModeBtn.classList.toggle("active", isAutofill);
        autofillModeBtn.setAttribute("aria-pressed", String(isAutofill));
      }
      if (manualModeBtn) {
        manualModeBtn.classList.toggle("active", !isAutofill);
        manualModeBtn.setAttribute("aria-pressed", String(!isAutofill));
      }
    };
    swapPanel(dialog, apply);
    if (focus) {
      focusIfFinePointer(isAutofill ? snippetInputEl : primaryInputEl);
    }
  }

  function getMode() {
    return mode;
  }

  function syncAttachBtn() {
    if (attachBtn && attachSelectEl) {
      attachBtn.hidden = !isExtractableUploadFilename(attachSelectEl.value);
    }
  }

  function setBusy(busy) {
    loadingEl.hidden = !busy;
    browseBtn.disabled = busy;
    if (clearFileBtn) clearFileBtn.disabled = busy;
    if (attachBtn) attachBtn.disabled = busy;
    if (snippetBtnEl) snippetBtnEl.disabled = busy;
    if (snippetInputEl) snippetInputEl.disabled = busy;
    zone.classList.toggle("is-busy", busy);
  }

  function reset() {
    if (abortCtrl) {
      abortCtrl.abort();
      abortCtrl = null;
    }
    dragDepth = 0;
    zone.classList.remove("drag-over", "is-busy");
    clearStagedFile();
    hideBanner();
    loadingEl.hidden = true;
    statusEl.hidden = true;
    statusEl.textContent = "";
    errorEl.hidden = true;
    errorEl.textContent = "";
    browseBtn.disabled = false;
    if (clearFileBtn) clearFileBtn.disabled = false;
    if (attachBtn) attachBtn.disabled = false;
    if (snippetBtnEl) snippetBtnEl.disabled = false;
    if (snippetInputEl) {
      snippetInputEl.disabled = false;
      snippetInputEl.value = "";
    }
    syncAttachBtn();
  }

  async function runExtraction({ file = null, existingFilename = "", snippetText = "" }) {
    if (!state.activeTripId) return;
    if (abortCtrl) abortCtrl.abort();
    abortCtrl = new AbortController();

    errorEl.hidden = true;
    errorEl.textContent = "";
    statusEl.hidden = true;
    statusEl.textContent = "";

    const form = new FormData();
    form.append("target", target);
    form.append("stage", getStage ? getStage() : "");
    if (getTemplateType) form.append("template_type", getTemplateType() || "");
    form.append("existing_title", getExistingTitle ? getExistingTitle() : "");
    const cleanSnippet = String(snippetText || "").trim();
    if (file) {
      const named = normalizeScreenshotFile(file, getExistingTitle ? getExistingTitle() : "");
      form.append("file", named);
    } else if (existingFilename) {
      form.append("existing_filename", existingFilename);
    }
    if (cleanSnippet) {
      form.append("snippet_text", cleanSnippet.slice(0, 8000));
    }
    if (!file && !existingFilename && !cleanSnippet) {
      errorEl.textContent = "Paste text/URL or attach a screenshot or PDF first.";
      errorEl.hidden = false;
      snippetInputEl?.focus();
      return;
    }

    setBusy(true);
    try {
      const res = await apiJson(
        `/api/trips/${encodeURIComponent(state.activeTripId)}/extract-booking`,
        { method: "POST", body: form, signal: abortCtrl.signal },
      );
      if (Array.isArray(res.uploads) && state.tripDetail) {
        state.tripDetail.uploads = res.uploads;
        if (typeof onUploadsUpdated === "function") onUploadsUpdated();
        if (attachSelectEl) {
          const selectedName = res.upload?.filename || attachSelectEl.value;
          fillAttachmentSelect(attachSelectEl, selectedName);
          syncAttachBtn();
        }
      }
      const filled = onExtracted(res.extracted || {}, res.upload || null) || [];
      clearStagedFile();
      const labels = filled.map((f) => f.label).filter(Boolean);
      const attachNote = res.upload?.filename ? ` · Attached ${res.upload.filename}` : "";
      const summaryText = labels.length
        ? `Autofilled — review & save (${labels.join(", ")}${attachNote})`
        : `Read by Gemini Helium${attachNote} — review & save`;
      showBanner(summaryText, { tone: "ok" });
      setMode("manual");
      flashAutofilled(filled.map((f) => f.el));
      const focusTarget = filled[0]?.el || primaryInputEl || saveBtnEl;
      focusIfFinePointer(focusTarget);
    } catch (err) {
      if (err?.name === "AbortError") return;
      errorEl.textContent = err?.message || "Could not extract details.";
      errorEl.hidden = false;
    } finally {
      setBusy(false);
    }
  }

  closeBtn?.addEventListener("click", () => closeDialog(dialog, "cancel"));
  autofillModeBtn?.addEventListener("click", () => setMode("autofill", { focus: true }));
  manualModeBtn?.addEventListener("click", () => setMode("manual", { focus: true }));

  browseBtn.addEventListener("click", () => fileEl.click());
  fileEl.addEventListener("change", () => {
    const f = fileEl.files?.[0];
    fileEl.value = "";
    if (f) stageFile(f);
  });
  clearFileBtn?.addEventListener("click", () => clearStagedFile());
  attachSelectEl?.addEventListener("change", syncAttachBtn);
  attachBtn?.addEventListener("click", () => {
    if (attachSelectEl?.value) runExtraction({ existingFilename: attachSelectEl.value });
  });

  if (snippetBtnEl) {
    const triggerExtract = () => {
      const txt = snippetInputEl ? snippetInputEl.value.trim() : "";
      runExtraction({ file: stagedFile, snippetText: txt });
    };
    snippetBtnEl.addEventListener("click", triggerExtract);
    snippetInputEl?.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
        if (event.isComposing || event.keyCode === 229) return;
        event.preventDefault();
        triggerExtract();
      }
    });
  }

  function isZoneDisabled() {
    return !zone || zone.hidden || Boolean(zone.closest("[hidden]"));
  }

  window.addEventListener("paste", (event) => {
    if (!dialog.open || isZoneDisabled()) return;
    const dt = event.clipboardData;
    if (!dt) return;
    let imageFile = null;
    for (const item of dt.items || []) {
      if (item.kind === "file") {
        const candidate = item.getAsFile();
        if (isExtractableFile(candidate)) {
          imageFile = candidate;
          break;
        }
      }
    }
    if (!imageFile) {
      for (const candidate of dt.files || []) {
        if (isExtractableFile(candidate)) {
          imageFile = candidate;
          break;
        }
      }
    }
    if (!imageFile) return;
    const plainText = (dt.getData("text/plain") || "").trim();
    if (plainText && event.target === snippetInputEl) return;
    event.preventDefault();
    stageFile(imageFile);
  });

  dialog.addEventListener("dragenter", (event) => {
    if (isZoneDisabled()) return;
    if (!Array.from(event.dataTransfer?.types || []).includes("Files")) return;
    event.preventDefault();
    dragDepth += 1;
    zone.classList.add("drag-over");
  });
  dialog.addEventListener("dragover", (event) => {
    if (isZoneDisabled()) return;
    if (!Array.from(event.dataTransfer?.types || []).includes("Files")) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
  });
  dialog.addEventListener("dragleave", (event) => {
    if (isZoneDisabled()) return;
    if (!Array.from(event.dataTransfer?.types || []).includes("Files")) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) zone.classList.remove("drag-over");
  });
  dialog.addEventListener("drop", (event) => {
    if (isZoneDisabled()) return;
    const files = event.dataTransfer?.files;
    if (!files?.length) return;
    event.preventDefault();
    dragDepth = 0;
    zone.classList.remove("drag-over");
    const candidate = Array.from(files).find(isExtractableFile);
    if (candidate) {
      stageFile(candidate);
    } else {
      errorEl.textContent = "Please drop an image screenshot (PNG, JPEG, WebP, HEIC) or PDF confirmation.";
      errorEl.hidden = false;
    }
  });

  return { reset, syncAttachBtn, setMode, getMode, showBanner, hideBanner };
}
