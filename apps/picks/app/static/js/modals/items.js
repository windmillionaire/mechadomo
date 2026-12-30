/* Picks — Add to Library (AI Research & Add), Edit Item & CSV Import Modals */

import { closeDialog, focusIfFinePointer, openDialog, showToast, tbIcon } from "toolbox-ui";
import { apiJson, refreshAllData } from "../api.js";
import { $, isAcceptedAttachment, renderRatingButtons, setBtnLoading } from "../dom.js";
import { appHooks, state } from "../state.js";

let _addItemFile = null;
let _addItemAbort = null;

function setAddItemStatus(message, { tone = "ok" } = {}) {
  const el = $("add-item-status");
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

function renderAddItemChip() {
  const slot = $("add-item-chip-slot");
  if (!slot) return;
  slot.replaceChildren();
  if (!_addItemFile) {
    slot.hidden = true;
    return;
  }
  const chip = document.createElement("span");
  chip.className = "autofill-preview-chip";
  const nameSpan = document.createElement("span");
  nameSpan.className = "truncate";
  const kb = Math.max(1, Math.round((_addItemFile.size || 0) / 1024));
  nameSpan.textContent = `${_addItemFile.name || "attachment"} (${kb} KB)`;

  const removeBtn = document.createElement("button");
  removeBtn.type = "button";
  removeBtn.className = "btn-chip-close btn-icon-danger";
  removeBtn.setAttribute("aria-label", `Remove ${_addItemFile.name || "attachment"}`);
  removeBtn.append(tbIcon("close", "sm"));
  removeBtn.addEventListener("click", () => clearAddItemAttachment());

  chip.append(nameSpan, removeBtn);
  slot.append(chip);
  slot.hidden = false;
}

function setAddItemAttachment(file) {
  if (!file) return;
  if (!isAcceptedAttachment(file)) {
    setAddItemStatus("Unsupported file type. Use PNG, JPEG, WebP, GIF, HEIC, or PDF.", { tone: "danger" });
    return;
  }
  _addItemFile = file;
  renderAddItemChip();
  setAddItemStatus("");
}

function clearAddItemAttachment() {
  _addItemFile = null;
  const fi = $("add-item-file");
  if (fi) fi.value = "";
  renderAddItemChip();
}

function syncAddItemDialogUi() {
  const mediumHint = $("add-medium-input").value || "auto";
  const effectiveMedium = mediumHint === "auto" ? state.medium : mediumHint;
  const status = $("add-status-input").value || "want";
  const rating = $("add-rating-input").value || "";
  const isBook = effectiveMedium === "book";

  $("add-status-want-label").textContent = isBook ? "To Read" : "To Watch";
  $("add-status-consumed-label").textContent = isBook ? "Read" : "Watched";

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#add-medium-toggle button")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.addMedium === mediumHint));
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#add-status-toggle button")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.addStatus === status));
  });

  const ratingWrap = $("add-rating-picker");
  const showRating = status === "consumed";
  ratingWrap.hidden = !showRating;
  if (showRating) {
    renderRatingButtons(ratingWrap, rating, (nextRating) => {
      $("add-rating-input").value = nextRating;
      syncAddItemDialogUi();
    });
  } else {
    ratingWrap.replaceChildren();
  }
}

function resetAddItemDialog() {
  if (_addItemAbort) {
    _addItemAbort.abort();
    _addItemAbort = null;
  }
  $("add-item-text").value = "";
  clearAddItemAttachment();
  setAddItemStatus("");
  setBtnLoading($("add-item-submit"), false);
}

export function openAddItemDialog() {
  resetAddItemDialog();
  $("add-medium-input").value = "auto";
  $("add-status-input").value = "want";
  $("add-rating-input").value = "";
  syncAddItemDialogUi();
  openDialog($("add-item-dialog"), { initialFocus: $("add-item-text") });
}

export function initAddItemDialog() {
  const dlg = $("add-item-dialog");
  const textInput = $("add-item-text");

  $("add-item-browse-btn").addEventListener("click", () => {
    $("add-item-file").click();
  });

  $("add-item-file").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (file) setAddItemAttachment(file);
  });

  dlg.addEventListener("paste", (e) => {
    const items = e.clipboardData?.items;
    if (!items) return;
    for (const item of items) {
      if (item.kind === "file") {
        const file = item.getAsFile();
        if (file && isAcceptedAttachment(file)) {
          e.preventDefault();
          setAddItemAttachment(file);
          return;
        }
      }
    }
  });

  dlg.addEventListener("dragover", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
    textInput.classList.add("is-dragover");
  });
  dlg.addEventListener("dragleave", (e) => {
    if (e.relatedTarget && dlg.contains(e.relatedTarget)) return;
    textInput.classList.remove("is-dragover");
  });
  dlg.addEventListener("drop", (e) => {
    const file = e.dataTransfer?.files?.[0];
    textInput.classList.remove("is-dragover");
    if (!file) return;
    e.preventDefault();
    setAddItemAttachment(file);
  });

  $("add-item-text").addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey || (!e.shiftKey && !$("add-item-text").value.includes("\n")))) {
      e.preventDefault();
      $("add-item-form").requestSubmit();
    }
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#add-medium-toggle button")).forEach((btn) => {
    btn.addEventListener("mousedown", (e) => {
      if (document.activeElement === textInput) e.preventDefault();
    });
    btn.addEventListener("click", (e) => {
      $("add-medium-input").value = btn.dataset.addMedium;
      syncAddItemDialogUi();
      if (e.detail > 0 && document.activeElement !== textInput) {
        focusIfFinePointer(textInput);
      }
    });
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#add-status-toggle button")).forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.addStatus;
      $("add-status-input").value = next;
      if (next !== "consumed") $("add-rating-input").value = "";
      syncAddItemDialogUi();
    });
  });

  $("add-item-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const rawText = $("add-item-text").value.trim();
    if (!rawText && !_addItemFile) {
      setAddItemStatus("Enter a title, URL, details, or attach a cover/poster image first.", { tone: "danger" });
      $("add-item-text").focus();
      return;
    }

    const submitBtn = $("add-item-submit");
    if (submitBtn.dataset.loading === "true") return;
    if (_addItemAbort) _addItemAbort.abort();
    _addItemAbort = new AbortController();

    setBtnLoading(submitBtn, true);
    setAddItemStatus("");

    try {
      const status = $("add-status-input").value || "want";
      const rating = status === "consumed" ? $("add-rating-input").value || "" : "";
      const fd = new FormData();
      fd.append("medium", $("add-medium-input").value || "auto");
      fd.append("status", status);
      if (rating) fd.append("rating", rating);
      if (rawText) fd.append("query", rawText);
      if (_addItemFile) fd.append("file", _addItemFile);

      const resp = await fetch("/api/library/quick-add", {
        method: "POST",
        credentials: "same-origin",
        body: fd,
        signal: _addItemAbort.signal,
      });
      if (resp.status === 401) {
        closeDialog(dlg);
        appHooks.showAuthGate?.();
        return;
      }
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || data.error || `Could not add item (${resp.status})`);
      }

      closeDialog(dlg);
      const saved = data.item || {};
      const detail = [saved.creator, saved.release_year].filter(Boolean).join(", ");
      const displayTitle = detail ? `"${saved.title || rawText}" (${detail})` : `"${saved.title || rawText}"`;
      const destLabel =
        saved.medium && saved.medium !== state.medium
          ? ` to ${saved.medium === "movie" ? "Movies" : "Books"}`
          : "";
      const syncTarget = state.sync?.name || "connector";
      showToast(
        data.sync_queued
          ? `Added ${displayTitle}${destLabel} — syncing to ${syncTarget}.`
          : `Added ${displayTitle}${destLabel}.`,
        { tone: "ok" },
      );
      await refreshAllData();
    } catch (err) {
      if (err?.name === "AbortError") return;
      setAddItemStatus(err?.message || "Could not research and add item.", { tone: "danger" });
    } finally {
      setBtnLoading(submitBtn, false);
    }
  });

  dlg.addEventListener("close", () => {
    dlg.returnValue = "";
    resetAddItemDialog();
  });
}

export function syncItemDialogUi() {
  const manualMedium = $("item-medium-input").value || "book";
  const status = $("item-status-input").value || "want";
  const rating = $("item-rating-input").value || "";
  const isBook = manualMedium === "book";

  $("item-status-want-label").textContent = isBook ? "To Read" : "To Watch";
  $("item-status-consumed-label").textContent = isBook ? "Read" : "Watched";
  $("item-title-input").placeholder = isBook ? "e.g. The Secret History" : "e.g. The Wailing";
  $("item-creator-label").textContent = isBook ? "Author" : "Director";
  $("item-extra-label").textContent = isBook ? "Translator" : "Trailer URL";

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#item-medium-toggle button")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.itemMedium === manualMedium));
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#item-status-toggle button")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.itemStatus === status));
  });

  const ratingWrap = $("item-rating-picker");
  const showRating = status === "consumed";
  ratingWrap.hidden = !showRating;
  if (showRating) {
    renderRatingButtons(ratingWrap, rating, (nextRating) => {
      $("item-rating-input").value = nextRating;
      syncItemDialogUi();
    });
  } else {
    ratingWrap.replaceChildren();
  }
}

export function openItemDialog(item, { defaultStatus = "" } = {}) {
  if (!item?.id) {
    openAddItemDialog();
    return;
  }
  const medium = item.medium || state.medium;
  const status = defaultStatus || item.status || "want";
  const rating = status === "consumed" ? (item.rating || "") : "";

  $("item-dialog-title").textContent = `Edit "${item.title}"`;
  $("item-edit-id").value = item.id;
  $("item-medium-input").value = medium;
  $("item-status-input").value = status;
  $("item-rating-input").value = rating;
  $("item-cover-url-input").value = item.cover_url || "";
  $("item-length-input").value = item.runtime_or_pages || "";
  $("item-title-input").value = item.title || "";
  $("item-creator-input").value = item.creator || "";
  $("item-year-input").value = item.release_year || "";
  $("item-genres-input").value = (item.genres || []).join(", ");
  $("item-subgenre-input").value = item.subgenre || "";
  $("item-extra-input").value = medium === "book" ? item.translator || "" : item.trailer_url || "";
  $("item-desc-input").value = item.description || "";
  $("item-notes-input").value = item.notes || "";
  setBtnLoading($("item-dialog-submit"), false);

  syncItemDialogUi();
  openDialog($("item-dialog"), { initialFocus: $("item-title-input") });
}

export function initEditItemDialog() {
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#item-medium-toggle button")).forEach((btn) => {
    btn.addEventListener("click", () => {
      $("item-medium-input").value = btn.dataset.itemMedium;
      syncItemDialogUi();
    });
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#item-status-toggle button")).forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.itemStatus;
      $("item-status-input").value = next;
      if (next !== "consumed") $("item-rating-input").value = "";
      syncItemDialogUi();
    });
  });

  $("item-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("item-edit-id").value.trim();
    const medium = $("item-medium-input").value;
    const status = $("item-status-input").value;
    const title = $("item-title-input").value.trim();
    const rating = status === "consumed" ? $("item-rating-input").value : "";
    if (!title) {
      $("item-title-input").focus();
      return;
    }

    const submitBtn = $("item-dialog-submit");
    setBtnLoading(submitBtn, true);

    const payload = {
      medium,
      status,
      title,
      creator: $("item-creator-input").value.trim(),
      release_year: $("item-year-input").value.trim() || null,
      genres: $("item-genres-input").value.trim(),
      subgenre: $("item-subgenre-input").value.trim(),
      rating,
      translator: medium === "book" ? $("item-extra-input").value.trim() : "",
      trailer_url: medium === "movie" ? $("item-extra-input").value.trim() : "",
      cover_url: $("item-cover-url-input").value.trim(),
      runtime_or_pages: $("item-length-input").value.trim(),
      description: $("item-desc-input").value.trim(),
      notes: $("item-notes-input").value.trim(),
    };

    try {
      if (editId) {
        await apiJson(`/api/library/${encodeURIComponent(editId)}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        closeDialog($("item-dialog"));
        showToast(`Saved "${title}".`, { tone: "ok" });
      }
      await refreshAllData();
    } catch (err) {
      showToast(err.message || "Could not save item.", { tone: "danger" });
    } finally {
      setBtnLoading(submitBtn, false);
    }
  });
}

export function initCsvDialog() {
  $("open-csv-btn").addEventListener("click", () => {
    $("csv-medium-select").value = state.medium;
    $("csv-file-input").value = "";
    $("csv-status").textContent = "";
    openDialog($("csv-dialog"));
  });
  $("csv-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = $("csv-file-input").files?.[0];
    if (!file) {
      $("csv-status").textContent = "Choose a CSV file first.";
      return;
    }
    const btn = $("csv-submit-btn");
    setBtnLoading(btn, true);
    $("csv-status").textContent = "Importing...";
    try {
      const csvText = await file.text();
      const res = await apiJson("/api/library/import-csv", {
        method: "POST",
        body: JSON.stringify({ medium: $("csv-medium-select").value, csv_text: csvText }),
      });
      closeDialog($("csv-dialog"));
      showToast(`Imported ${res.created} new, updated ${res.updated}.`, { tone: "ok" });
      await refreshAllData();
    } catch (err) {
      $("csv-status").textContent = err.message || "Import failed.";
    } finally {
      setBtnLoading(btn, false);
    }
  });
}
