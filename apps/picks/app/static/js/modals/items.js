/* Picks — Add to Library (AI Research & Add), Edit Item & CSV Import Modals */

import {
  closeDialog,
  focusIfFinePointer,
  getTimezoneHeaders,
  openDialog,
  openShareModal,
  safeHttpUrl,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { apiJson, refreshAllData } from "../api.js";
import {
  $,
  buildCoverMonogramTile,
  googleSearchUrl,
  isAcceptedAttachment,
  isSyntheticTrailerSearchUrl,
  renderRatingButtons,
  setBtnLoading,
  youtubeTrailerSearchUrl,
} from "../dom.js";
import { appHooks, state } from "../state.js";

let _addItemFile = null;
let _addItemAbort = null;
let _csvFile = null;
let _detailEnrichAbort = null;
let _detailItemId = "";
const _enrichAttemptedIds = new Set();

export function clearEnrichCache() {
  _enrichAttemptedIds.clear();
}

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
        headers: getTimezoneHeaders(state.suitePrefs),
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
  const cleanTrailer =
    medium === "movie" && !isSyntheticTrailerSearchUrl(item.trailer_url)
      ? item.trailer_url || ""
      : "";
  $("item-extra-input").value = medium === "book" ? item.translator || "" : cleanTrailer;
  $("item-desc-input").value = item.description || "";
  $("item-notes-input").value = item.notes || "";
  setBtnLoading($("item-dialog-submit"), false);

  syncItemDialogUi();
  openDialog($("item-dialog"), { initialFocus: $("item-title-input") });
}

export function initEditItemDialog() {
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
        _enrichAttemptedIds.delete(editId);
        closeDialog($("item-dialog"));
      }
      await refreshAllData();
    } catch (err) {
      showToast(err.message || "Could not save item.", { tone: "danger" });
    } finally {
      setBtnLoading(submitBtn, false);
    }
  });
}

function makeDetailCoverPlaceholder(item) {
  return buildCoverMonogramTile(item, { className: "pick-cover-placeholder" });
}

function detailStatusLabel(item) {
  const isBook = item.medium === "book";
  if (item.status === "consumed") return isBook ? "Read" : "Watched";
  if (item.status === "passed") return "Passed";
  return isBook ? "To Read" : "To Watch";
}

export function itemNeedsEnrich(item) {
  if (!item?.id) return false;
  if (_enrichAttemptedIds.has(item.id)) return false;
  const isMovie = item.medium === "movie";
  const hasRealTrailer =
    Boolean(String(item.trailer_url || "").trim()) && !isSyntheticTrailerSearchUrl(item.trailer_url);
  return (
    !String(item.cover_url || "").trim() ||
    !String(item.description || "").trim() ||
    !String(item.runtime_or_pages || "").trim() ||
    !String(item.creator || "").trim() ||
    !item.release_year ||
    (isMovie && !hasRealTrailer)
  );
}

function renderItemDetailDialog(item, { enriching = false } = {}) {
  const isBook = item.medium === "book";
  const kicker = $("item-detail-kicker");
  if (kicker) {
    kicker.textContent = `${isBook ? "Book" : "Movie"} · ${detailStatusLabel(item)}`;
  }

  const content = $("item-detail-content");
  content.replaceChildren();

  const card = document.createElement("div");
  card.className = "item-detail-card";

  const top = document.createElement("div");
  top.className = "pick-top";

  const coverUrl = safeHttpUrl(item.cover_url);
  if (coverUrl) {
    const img = document.createElement("img");
    img.className = "pick-cover";
    img.src = coverUrl;
    img.alt = `${item.title} cover`;
    img.onerror = () => img.replaceWith(makeDetailCoverPlaceholder(item));
    top.append(img);
  } else {
    top.append(makeDetailCoverPlaceholder(item));
  }

  const head = document.createElement("header");
  head.className = "pick-header";

  const badges = document.createElement("div");
  badges.className = "pick-badges";
  if (item.rating) {
    const rb = document.createElement("span");
    rb.className =
      item.rating === "Great" ? "badge pill-ok" : item.rating === "Bad" ? "badge pill-danger" : "badge";
    rb.textContent = item.rating;
    badges.append(rb);
  }
  for (const g of (item.genres || []).slice(0, 3)) {
    const b = document.createElement("span");
    b.className = "badge";
    b.textContent = g;
    badges.append(b);
  }
  if (item.external_sync_status === "synced") {
    const sb = document.createElement("span");
    sb.className = "badge pill-ok";
    sb.textContent = "Synced";
    badges.append(sb);
  } else if (item.external_sync_status === "pending") {
    const pb = document.createElement("span");
    pb.className = "badge pill-warn";
    pb.textContent = "Sync pending";
    badges.append(pb);
  } else if (item.external_sync_status === "error") {
    const eb = document.createElement("span");
    eb.className = "badge pill-danger";
    eb.title = item.external_sync_error || "Sync failed";
    eb.textContent = "Sync error";
    badges.append(eb);
  }
  if (badges.childElementCount > 0) head.append(badges);

  const titleEl = document.createElement("h2");
  titleEl.id = "item-detail-title";
  titleEl.className = "pick-title";
  titleEl.textContent = item.title;
  head.append(titleEl);

  const bylineParts = [
    item.creator,
    item.release_year ? String(item.release_year) : "",
    item.runtime_or_pages || "",
  ].filter(Boolean);
  if (bylineParts.length > 0) {
    const byline = document.createElement("div");
    byline.className = "pick-byline";
    byline.textContent = bylineParts.join(" · ");
    head.append(byline);
  }

  if (isBook && item.translator) {
    const tr = document.createElement("div");
    tr.className = "muted tiny";
    tr.textContent = `Translated by ${item.translator}`;
    head.append(tr);
  }

  if (item.subgenre) {
    const subg = document.createElement("div");
    subg.className = "muted tiny";
    subg.textContent = item.subgenre;
    head.append(subg);
  }

  top.append(head);
  card.append(top);

  if (item.description) {
    const desc = document.createElement("p");
    desc.className = "pick-desc";
    desc.textContent = item.description;
    card.append(desc);
  }

  const normText = (raw) =>
    String(raw || "")
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();
  if (item.notes && (!item.description || normText(item.notes) !== normText(item.description))) {
    const notes = document.createElement("p");
    notes.className = "item-detail-notes";
    const lbl = document.createElement("span");
    lbl.className = "item-detail-notes-label";
    lbl.textContent = "Notes:";
    notes.append(lbl, document.createTextNode(item.notes));
    card.append(notes);
  }

  if (item.status === "passed" && item.pass_reason) {
    const pr = document.createElement("p");
    pr.className = "item-detail-notes";
    const lbl = document.createElement("span");
    lbl.className = "item-detail-notes-label";
    lbl.textContent = "Passed:";
    pr.append(lbl, document.createTextNode(item.pass_reason));
    card.append(pr);
  }

  if (enriching) {
    const status = document.createElement("p");
    status.className = "muted tiny";
    status.setAttribute("role", "status");
    status.textContent = "Fetching cover & details...";
    card.append(status);
  }

  const rawTrailerUrl = !isBook ? safeHttpUrl(item.trailer_url) : "";
  const realTrailerUrl =
    rawTrailerUrl && !isSyntheticTrailerSearchUrl(rawTrailerUrl) ? rawTrailerUrl : "";
  const trailerUrl = realTrailerUrl || (!isBook ? youtubeTrailerSearchUrl(item) : "");
  const googleUrl = googleSearchUrl(item);
  const externalUrl = safeHttpUrl(item.external_url);
  if (trailerUrl || googleUrl || externalUrl) {
    const links = document.createElement("div");
    links.className = "pick-links";
    if (trailerUrl) {
      const a = document.createElement("a");
      a.href = trailerUrl;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      const lbl = document.createElement("span");
      lbl.textContent = realTrailerUrl ? "Trailer" : "Search Trailer";
      a.append(lbl, tbIcon("external", "sm"));
      links.append(a);
    }
    if (googleUrl) {
      const g = document.createElement("a");
      g.href = googleUrl;
      g.target = "_blank";
      g.rel = "noopener noreferrer";
      const lbl = document.createElement("span");
      lbl.textContent = "Google";
      g.append(lbl, tbIcon("external", "sm"));
      links.append(g);
    }
    if (externalUrl) {
      const ext = document.createElement("a");
      ext.href = externalUrl;
      ext.target = "_blank";
      ext.rel = "noopener noreferrer";
      const lbl = document.createElement("span");
      lbl.textContent = state.sync?.name || "Synced entry";
      ext.append(lbl, tbIcon("external", "sm"));
      links.append(ext);
    }
    card.append(links);
  }

  content.append(card);

  const foot = $("item-detail-foot");
  foot.replaceChildren();

  const actions = document.createElement("div");
  actions.className = "item-detail-foot-actions";

  const dlg = $("item-detail-dialog");
  if (item.status !== "consumed") {
    const markBtn = document.createElement("button");
    markBtn.type = "button";
    markBtn.className = "btn btn-primary btn-sm";
    const ms = document.createElement("span");
    ms.textContent = isBook ? "Mark Read" : "Mark Watched";
    markBtn.append(ms);
    markBtn.addEventListener("click", () => {
      closeDialog(dlg);
      openItemDialog(item, { defaultStatus: "consumed" });
    });
    actions.append(markBtn);
  }

  const simBtn = document.createElement("button");
  simBtn.type = "button";
  simBtn.className = "btn btn-ai btn-sm";
  const simLbl = document.createElement("span");
  simLbl.textContent = "Similar";
  simBtn.append(tbIcon("robot"), simLbl);
  simBtn.addEventListener("click", () => {
    closeDialog(dlg);
    appHooks.setActiveTab?.("explore");
    appHooks.startExploration?.({
      query: `Recommendations inspired by ${item.title} (${item.creator || ""})`,
      label: `Like ${item.title}`,
      genre: (item.genres && item.genres[0]) || "",
    });
  });
  actions.append(simBtn);

  const editBtn = document.createElement("button");
  editBtn.type = "button";
  editBtn.className = "btn btn-secondary btn-sm";
  const edLbl = document.createElement("span");
  edLbl.textContent = "Edit";
  editBtn.append(edLbl);
  editBtn.addEventListener("click", () => {
    closeDialog(dlg);
    openItemDialog(item);
  });
  actions.append(editBtn);

  if (state.capabilities?.share_enabled) {
    const shareBtn = document.createElement("button");
    shareBtn.type = "button";
    shareBtn.className = "btn btn-secondary btn-sm";
    const shLbl = document.createElement("span");
    shLbl.textContent = "Share";
    shareBtn.append(tbIcon("share", "sm"), shLbl);
    shareBtn.addEventListener("click", () => {
      closeDialog(dlg);
      void openShareModal({
        itemType: item.medium,
        itemId: item.id,
        itemTitle: item.title,
        itemSubtitle: bylineParts.join(" · "),
        apiFetch: apiJson,
      });
    });
    actions.append(shareBtn);
  }

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn btn-ghost btn-sm";
  closeBtn.setAttribute("commandfor", "item-detail-dialog");
  closeBtn.setAttribute("command", "close");
  const clLbl = document.createElement("span");
  clLbl.textContent = "Close";
  closeBtn.append(clLbl);

  foot.append(actions, closeBtn);
}

export function openItemDetailDialog(item) {
  if (!item?.id) return;
  if (_detailEnrichAbort) {
    _detailEnrichAbort.abort();
    _detailEnrichAbort = null;
  }
  _detailItemId = item.id;
  const shouldEnrich = itemNeedsEnrich(item);
  renderItemDetailDialog(item, { enriching: shouldEnrich });
  const dlg = $("item-detail-dialog");
  openDialog(dlg);

  if (!shouldEnrich) return;
  const ctrl = new AbortController();
  _detailEnrichAbort = ctrl;
  const targetId = item.id;
  apiJson(`/api/library/${encodeURIComponent(targetId)}/enrich`, {
    method: "POST",
    signal: ctrl.signal,
  })
    .then((data) => {
      if (ctrl.signal.aborted) return;
      _enrichAttemptedIds.add(targetId);
      const updated = data?.item || item;
      const replaceIn = (arr) => {
        if (!Array.isArray(arr)) return;
        const idx = arr.findIndex((x) => x.id === targetId);
        if (idx >= 0) arr[idx] = updated;
      };
      replaceIn(state.shelfItems);
      replaceIn(state.stackItems);
      replaceIn(state.unpinnedWantPool);
      if (_detailItemId === targetId && dlg.open) {
        renderItemDetailDialog(updated, { enriching: false });
      }
      if (data?.enriched) {
        appHooks.renderShelfList?.();
      }
    })
    .catch((err) => {
      if (err?.name === "AbortError" || _detailItemId !== targetId) return;
      if (dlg.open) {
        renderItemDetailDialog(item, { enriching: false });
      }
    })
    .finally(() => {
      if (_detailEnrichAbort === ctrl) _detailEnrichAbort = null;
    });
}

export function initItemDetailDialog() {
  const dlg = $("item-detail-dialog");
  if (!dlg) return;
  dlg.addEventListener("close", () => {
    if (_detailEnrichAbort) {
      _detailEnrichAbort.abort();
      _detailEnrichAbort = null;
    }
    _detailItemId = "";
  });
}

function syncCsvFileUi() {
  const nameEl = $("csv-file-name");
  const clearBtn = $("csv-file-clear");
  if (!nameEl || !clearBtn) return;
  if (!_csvFile) {
    nameEl.textContent = "No file selected";
    nameEl.classList.add("muted");
    clearBtn.hidden = true;
    return;
  }
  const kb = Math.max(1, Math.round((_csvFile.size || 0) / 1024));
  nameEl.textContent = `${_csvFile.name || "library.csv"} (${kb} KB)`;
  nameEl.classList.remove("muted");
  clearBtn.hidden = false;
}

function setCsvFile(file) {
  _csvFile = file || null;
  if (!file) {
    const input = $("csv-file-input");
    if (input) input.value = "";
  }
  syncCsvFileUi();
  if (file) {
    $("csv-status").textContent = "";
  }
}

export function openCsvDialog() {
  $("csv-medium-select").value = state.medium;
  setCsvFile(null);
  $("csv-status").textContent = "";
  openDialog($("csv-dialog"));
}

export function initCsvDialog() {
  const dlg = $("csv-dialog");
  const input = $("csv-file-input");
  const dropzone = $("csv-dropzone");

  $("open-csv-btn")?.addEventListener("click", () => openCsvDialog());
  input?.addEventListener("change", (e) => {
    setCsvFile(e.target.files?.[0] || null);
  });
  $("csv-file-clear")?.addEventListener("click", () => {
    setCsvFile(null);
  });
  if (dropzone) {
    dropzone.addEventListener("dragover", (e) => {
      if (!e.dataTransfer?.types?.includes("Files")) return;
      e.preventDefault();
      dropzone.classList.add("is-dragover");
    });
    dropzone.addEventListener("dragleave", (e) => {
      if (e.relatedTarget && dropzone.contains(e.relatedTarget)) return;
      dropzone.classList.remove("is-dragover");
    });
    dropzone.addEventListener("drop", (e) => {
      dropzone.classList.remove("is-dragover");
      const file = e.dataTransfer?.files?.[0];
      if (!file) return;
      e.preventDefault();
      if (!/\.csv$/i.test(file.name || "") && !String(file.type || "").toLowerCase().includes("csv")) {
        $("csv-status").textContent = "Please drop a .csv file.";
        return;
      }
      setCsvFile(file);
    });
  }
  dlg?.addEventListener("close", () => {
    setCsvFile(null);
    $("csv-status").textContent = "";
  });

  $("csv-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = _csvFile || input?.files?.[0];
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
      closeDialog(dlg);
      showToast(`Imported ${res.created} new, updated ${res.updated}.`, { tone: "ok" });
      await refreshAllData();
    } catch (err) {
      $("csv-status").textContent = err.message || "Import failed.";
    } finally {
      setBtnLoading(btn, false);
    }
  });
}
