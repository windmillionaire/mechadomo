/* Personal Toolbox Shared UI Chassis — Cross-App "Remember" Modal & Memory Bridge Helpers */

import { disableAutofill } from "./autofill.js";
import { closeDialog, openDialog } from "./dialog.js";
import { tbIcon } from "./icons.js";
import { focusIfFinePointer } from "./motion.js";
import { showToast, showUndoToast } from "./toast.js";
import { safeHttpUrl } from "./url.js";

const NEW_DECK_SENTINEL = "__tb_new_deck__";

/**
 * @typedef {(url: string, opts?: Omit<RequestInit, "body"> & { body?: any }) => Promise<any>} MemoryApiFetchFn
 */

/**
 * @typedef {object} RememberDialogOptions
 * @property {string} [front]
 * @property {string} [back]
 * @property {string} [hint]
 * @property {string} [notes]
 * @property {"basic" | "cloze"} [cardType]
 * @property {string} [defaultDeck]
 * @property {string[]} [tags]
 * @property {string} [sourceText]
 * @property {string} [sourceHeading]
 * @property {string} [sourceId]
 * @property {Record<string, any>} [sourceRef]
 * @property {string} [sourceLabel]
 * @property {string} [sourceUrl]
 * @property {string} [sourceMediaId]
 * @property {string} [mediaPreviewUrl]
 * @property {string} [svgMarkup]
 * @property {string} [ttsDialect]
 * @property {boolean} [audioFirst]
 * @property {string} [audioText]
 * @property {boolean} [autoDraft]
 * @property {string} [dialogTitle]
 * @property {MemoryApiFetchFn | null} [apiFetch]
 * @property {((ctx: { sourceText: string, sourceHeading: string, deck: string }) => Promise<{ front?: string, back?: string, hint?: string, card_type?: string } | null>) | null} [draftFn]
 * @property {((card: any, response: any) => void) | null} [onSaved]
 * @property {((cardId: string) => void) | null} [onUndone]
 */

/**
 * Default JSON/FormData fetch helper for host-origin `/api/memory/*` routes.
 * @param {string} url
 * @param {Omit<RequestInit, "body"> & { body?: any }} [opts]
 * @returns {Promise<any>}
 */
async function defaultApiFetch(url, opts = {}) {
  /** @type {RequestInit} */
  const init = {
    credentials: "same-origin",
    ...opts,
  };
  const rawBody = opts.body;
  if (
    rawBody !== undefined &&
    rawBody !== null &&
    typeof rawBody === "object" &&
    !(rawBody instanceof FormData) &&
    !(rawBody instanceof Blob)
  ) {
    init.headers = {
      "Content-Type": "application/json",
      ...opts.headers,
    };
    init.body = JSON.stringify(rawBody);
  }
  const resp = await fetch(url, init);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(String(data?.detail || data?.error || `Request failed (${resp.status})`));
  }
  return data;
}

/**
 * True when the host app's `/api/bootstrap` payload indicates Memory bridge is active.
 * @param {any} bootstrap
 * @returns {boolean}
 */
export function isMemoryEnabled(bootstrap) {
  return Boolean(bootstrap?.capabilities?.memory);
}

/**
 * Resolve the public origin URL for Memory from a `/api/bootstrap` payload.
 * @param {any} bootstrap
 * @returns {string}
 */
export function getMemoryOrigin(bootstrap) {
  const raw = String(bootstrap?.memory_origin || "").trim();
  return safeHttpUrl(raw) || "";
}

/**
 * Fetch the user's Memory decks via the host app's `/api/memory/decks` proxy.
 * @param {{ apiFetch?: MemoryApiFetchFn | null }} [opts]
 * @returns {Promise<{ configured: boolean, decks: Array<any>, memory_origin: string }>}
 */
export async function fetchMemoryDecks({ apiFetch = null } = {}) {
  const run = typeof apiFetch === "function" ? apiFetch : defaultApiFetch;
  try {
    const data = await run("/api/memory/decks", { method: "GET" });
    return {
      configured: Boolean(data?.configured),
      decks: Array.isArray(data?.decks) ? data.decks : [],
      memory_origin: String(data?.memory_origin || ""),
    };
  } catch {
    return { configured: false, decks: [], memory_origin: "" };
  }
}

/**
 * Fetch Memory cards linked back to a specific source item (`source_id`) in this app.
 * @param {string} [sourceId=""]
 * @param {{ apiFetch?: MemoryApiFetchFn | null }} [opts]
 * @returns {Promise<{ configured: boolean, cards: Array<any>, memory_origin: string }>}
 */
export async function fetchMemoryRefs(sourceId = "", { apiFetch = null } = {}) {
  const run = typeof apiFetch === "function" ? apiFetch : defaultApiFetch;
  const qs = sourceId ? `?source_id=${encodeURIComponent(sourceId)}` : "";
  try {
    const data = await run(`/api/memory/refs${qs}`, { method: "GET" });
    return {
      configured: Boolean(data?.configured),
      cards: Array.isArray(data?.cards) ? data.cards : [],
      memory_origin: String(data?.memory_origin || ""),
    };
  } catch {
    return { configured: false, cards: [], memory_origin: "" };
  }
}

/**
 * Open the shared Light-DOM "Remember" `<dialog>` allowing any app to save a flashcard to Memory.
 *
 * @param {RememberDialogOptions} [options]
 * @returns {Promise<any | null>} Resolves with the saved card object, or `null` if cancelled.
 */
export function openRememberDialog(options = {}) {
  if (typeof document === "undefined") return Promise.resolve(null);

  const runFetch = typeof options.apiFetch === "function" ? options.apiFetch : defaultApiFetch;
  const defaultDeck = String(options.defaultDeck || "General").trim() || "General";
  let cardType = options.cardType === "cloze" ? "cloze" : "basic";
  let attachedFile = /** @type {File | null} */ (null);
  let keepSourceMedia = Boolean(options.sourceMediaId);
  let keepSvg = Boolean(options.svgMarkup);
  let savedResult = /** @type {any | null} */ (null);
  let resolved = false;

  return new Promise((resolve) => {
    const finish = (val) => {
      if (resolved) return;
      resolved = true;
      resolve(val);
    };

    const dlg = /** @type {HTMLDialogElement} */ (document.createElement("dialog"));
    dlg.className = "tb-dialog tb-dialog-md tb-remember-dialog";
    dlg.setAttribute("closedby", "any");
    dlg.setAttribute("aria-label", options.dialogTitle || "Remember in Memory");

    const shell = document.createElement("div");
    shell.className = "tb-dialog-shell";

    const head = document.createElement("div");
    head.className = "tb-dialog-head";
    const titleWrap = document.createElement("div");
    titleWrap.className = "tb-remember-head-title";
    const titleEl = document.createElement("h2");
    titleEl.textContent = options.dialogTitle || "Remember";
    titleWrap.append(tbIcon("memory", "md"), titleEl);

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "btn-icon";
    closeBtn.setAttribute("aria-label", "Close");
    closeBtn.append(tbIcon("close", "sm"));
    closeBtn.addEventListener("click", () => closeDialog(dlg));
    head.append(titleWrap, closeBtn);

    const form = document.createElement("form");
    form.className = "tb-remember-form";
    form.setAttribute("autocomplete", "off");

    const body = document.createElement("div");
    body.className = "tb-dialog-body tb-remember-body";

    // Row 1: Deck selector + Card Type segmented toggle
    const topRow = document.createElement("div");
    topRow.className = "tb-remember-top-row";

    const deckField = document.createElement("div");
    deckField.className = "tb-remember-field";
    const deckLbl = document.createElement("label");
    deckLbl.className = "field-label";
    deckLbl.textContent = "Deck";
    const deckId = `tb-rem-deck-${Math.random().toString(36).slice(2, 7)}`;
    deckLbl.htmlFor = deckId;

    const deckSelect = document.createElement("select");
    deckSelect.id = deckId;
    deckSelect.setAttribute("aria-label", "Target Memory deck");
    const defaultOpt = document.createElement("option");
    defaultOpt.value = defaultDeck;
    defaultOpt.textContent = defaultDeck;
    const newOpt = document.createElement("option");
    newOpt.value = NEW_DECK_SENTINEL;
    newOpt.textContent = "+ New deck…";
    deckSelect.append(defaultOpt, newOpt);

    const newDeckInput = disableAutofill(document.createElement("input"));
    newDeckInput.type = "text";
    newDeckInput.placeholder = "New deck name";
    newDeckInput.maxLength = 80;
    newDeckInput.hidden = true;
    newDeckInput.setAttribute("aria-label", "New deck name");

    deckSelect.addEventListener("change", () => {
      const isNew = deckSelect.value === NEW_DECK_SENTINEL;
      newDeckInput.hidden = !isNew;
      if (isNew) focusIfFinePointer(newDeckInput);
    });
    deckField.append(deckLbl, deckSelect, newDeckInput);

    const typeField = document.createElement("div");
    typeField.className = "tb-remember-field tb-remember-type-field";
    const typeLbl = document.createElement("span");
    typeLbl.className = "field-label";
    typeLbl.textContent = "Type";
    const seg = document.createElement("div");
    seg.className = "tb-segmented";
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-label", "Card type");

    const basicBtn = document.createElement("button");
    basicBtn.type = "button";
    basicBtn.setAttribute("aria-pressed", String(cardType === "basic"));
    const basicSpan = document.createElement("span");
    basicSpan.textContent = "Basic";
    basicBtn.append(basicSpan);

    const clozeBtn = document.createElement("button");
    clozeBtn.type = "button";
    clozeBtn.setAttribute("aria-pressed", String(cardType === "cloze"));
    const clozeSpan = document.createElement("span");
    clozeSpan.textContent = "Cloze";
    clozeBtn.append(clozeSpan);

    seg.append(basicBtn, clozeBtn);
    typeField.append(typeLbl, seg);
    topRow.append(deckField, typeField);
    body.append(topRow);

    // Optional AI Draft bar when sourceText is available
    const hasDraftSource = Boolean(
      (options.sourceText || "").trim() || (options.sourceHeading || "").trim(),
    );
    let draftBtn = /** @type {HTMLButtonElement | null} */ (null);
    const statusLine = document.createElement("div");
    statusLine.className = "muted tiny";
    statusLine.hidden = true;
    statusLine.setAttribute("role", "status");
    statusLine.setAttribute("aria-live", "polite");

    if (hasDraftSource) {
      const draftRow = document.createElement("div");
      draftRow.className = "tb-remember-draft-row";
      draftBtn = document.createElement("button");
      draftBtn.type = "button";
      draftBtn.className = "btn btn-ai btn-sm btn-loadable";
      const dContent = document.createElement("span");
      dContent.className = "btn-content";
      const dSpan = document.createElement("span");
      dSpan.textContent = "Draft with AI";
      dContent.append(tbIcon("robot", "sm"), dSpan);
      const dSpin = document.createElement("progress");
      dSpin.className = "tb-spinner tb-spinner-sm";
      dSpin.setAttribute("aria-label", "Drafting");
      draftBtn.append(dContent, dSpin);
      draftRow.append(draftBtn, statusLine);
      body.append(draftRow);
    }

    // Front & Back inputs
    const frontField = document.createElement("div");
    frontField.className = "tb-remember-field";
    const frontId = `tb-rem-front-${Math.random().toString(36).slice(2, 7)}`;
    const frontLbl = document.createElement("label");
    frontLbl.className = "field-label";
    frontLbl.htmlFor = frontId;
    frontLbl.textContent = cardType === "cloze" ? "Prompt with {{c1::answer}}" : "Front";
    const frontInput = disableAutofill(document.createElement("textarea"));
    frontInput.id = frontId;
    frontInput.className = "tb-autogrow";
    frontInput.rows = 3;
    frontInput.placeholder =
      cardType === "cloze" ? "The capital of Peru is {{c1::Lima}}." : "Question or cue...";
    frontInput.value = String(options.front || "");
    frontField.append(frontLbl, frontInput);

    const backField = document.createElement("div");
    backField.className = "tb-remember-field";
    const backId = `tb-rem-back-${Math.random().toString(36).slice(2, 7)}`;
    const backLbl = document.createElement("label");
    backLbl.className = "field-label";
    backLbl.htmlFor = backId;
    backLbl.textContent = cardType === "cloze" ? "Extra note (optional)" : "Back";
    const backInput = disableAutofill(document.createElement("textarea"));
    backInput.id = backId;
    backInput.className = "tb-autogrow";
    backInput.rows = 3;
    backInput.placeholder =
      cardType === "cloze" ? "Optional context shown after reveal..." : "Concise answer...";
    backInput.value = String(options.back || "");
    backField.append(backLbl, backInput);

    const syncCardTypeUi = () => {
      basicBtn.setAttribute("aria-pressed", String(cardType === "basic"));
      clozeBtn.setAttribute("aria-pressed", String(cardType === "cloze"));
      frontLbl.textContent = cardType === "cloze" ? "Prompt with {{c1::answer}}" : "Front";
      frontInput.placeholder =
        cardType === "cloze" ? "The capital of Peru is {{c1::Lima}}." : "Question or cue...";
      backLbl.textContent = cardType === "cloze" ? "Extra note (optional)" : "Back";
      backInput.placeholder =
        cardType === "cloze" ? "Optional context shown after reveal..." : "Concise answer...";
    };
    basicBtn.addEventListener("click", () => {
      cardType = "basic";
      syncCardTypeUi();
    });
    clozeBtn.addEventListener("click", () => {
      cardType = "cloze";
      syncCardTypeUi();
    });

    body.append(frontField, backField);

    // Optional attached visual chip (SVG or lesson image or uploaded image)
    const mediaPreview = document.createElement("div");
    mediaPreview.className = "tb-remember-media-preview";
    const renderMediaPreview = () => {
      mediaPreview.replaceChildren();
      if (attachedFile) {
        const chip = document.createElement("span");
        chip.className = "badge badge-accent";
        chip.textContent = `Image: ${attachedFile.name.slice(0, 32)}`;
        const rm = document.createElement("button");
        rm.type = "button";
        rm.className = "btn-chip-close";
        rm.setAttribute("aria-label", "Remove attached image");
        rm.append(tbIcon("close", "sm"));
        rm.addEventListener("click", () => {
          attachedFile = null;
          renderMediaPreview();
        });
        mediaPreview.append(chip, rm);
        mediaPreview.hidden = false;
      } else if (keepSourceMedia && options.sourceMediaId) {
        const chip = document.createElement("span");
        chip.className = "badge badge-accent";
        chip.textContent = "Attaches lesson illustration";
        const rm = document.createElement("button");
        rm.type = "button";
        rm.className = "btn-chip-close";
        rm.setAttribute("aria-label", "Detach illustration");
        rm.append(tbIcon("close", "sm"));
        rm.addEventListener("click", () => {
          keepSourceMedia = false;
          renderMediaPreview();
        });
        mediaPreview.append(chip, rm);
        mediaPreview.hidden = false;
      } else if (keepSvg && options.svgMarkup) {
        const chip = document.createElement("span");
        chip.className = "badge badge-accent";
        chip.textContent = "Attaches section diagram";
        const rm = document.createElement("button");
        rm.type = "button";
        rm.className = "btn-chip-close";
        rm.setAttribute("aria-label", "Detach diagram");
        rm.append(tbIcon("close", "sm"));
        rm.addEventListener("click", () => {
          keepSvg = false;
          renderMediaPreview();
        });
        mediaPreview.append(chip, rm);
        mediaPreview.hidden = false;
      } else {
        mediaPreview.hidden = true;
      }
    };
    renderMediaPreview();
    body.append(mediaPreview);

    // Collapsible details: Hint, Notes, Tags, Photo upload
    const details = document.createElement("details");
    details.className = "tb-disclosure";
    if (options.hint || options.notes || (Array.isArray(options.tags) && options.tags.length)) {
      details.open = false;
    }
    const summary = document.createElement("summary");
    summary.textContent = "Hint, tags & image";
    const extraWrap = document.createElement("div");
    extraWrap.className = "tb-remember-extras";

    const hintInput = disableAutofill(document.createElement("input"));
    hintInput.type = "text";
    hintInput.placeholder = "Short memory cue";
    hintInput.maxLength = 300;
    hintInput.value = String(options.hint || "");
    hintInput.setAttribute("aria-label", "Hint");

    const tagsInput = disableAutofill(document.createElement("input"));
    tagsInput.type = "text";
    tagsInput.placeholder = "Tags (comma-separated)";
    tagsInput.maxLength = 200;
    tagsInput.value = Array.isArray(options.tags) ? options.tags.join(", ") : "";
    tagsInput.setAttribute("aria-label", "Tags");

    const notesInput = disableAutofill(document.createElement("textarea"));
    notesInput.className = "tb-autogrow";
    notesInput.rows = 2;
    notesInput.placeholder = "Optional notes or source context...";
    notesInput.value = String(options.notes || "");
    notesInput.setAttribute("aria-label", "Notes");

    const fileInput = document.createElement("input");
    fileInput.type = "file";
    fileInput.accept = "image/*";
    fileInput.setAttribute("aria-label", "Attach image");
    fileInput.addEventListener("change", () => {
      attachedFile = fileInput.files?.[0] || null;
      renderMediaPreview();
    });

    const addLabeled = (labelText, control) => {
      const f = document.createElement("div");
      f.className = "tb-remember-field";
      const l = document.createElement("label");
      l.className = "field-label";
      l.textContent = labelText;
      f.append(l, control);
      extraWrap.append(f);
    };
    addLabeled("Hint", hintInput);
    addLabeled("Tags", tagsInput);
    addLabeled("Notes", notesInput);
    addLabeled("Image (optional)", fileInput);
    details.append(summary, extraWrap);
    body.append(details);

    const errBanner = document.createElement("p");
    errBanner.className = "error-banner";
    errBanner.hidden = true;
    body.append(errBanner);

    // Footer
    const foot = document.createElement("div");
    foot.className = "tb-dialog-foot";
    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "btn btn-ghost";
    const cancelSpan = document.createElement("span");
    cancelSpan.textContent = "Cancel";
    cancelBtn.append(cancelSpan);
    cancelBtn.addEventListener("click", () => closeDialog(dlg));

    const saveBtn = document.createElement("button");
    saveBtn.type = "submit";
    saveBtn.className = "btn btn-primary btn-loadable";
    const saveContent = document.createElement("span");
    saveContent.className = "btn-content";
    const saveSpan = document.createElement("span");
    saveSpan.textContent = "Save to Memory";
    saveContent.append(tbIcon("memory", "sm"), saveSpan);
    const saveSpin = document.createElement("progress");
    saveSpin.className = "tb-spinner tb-spinner-sm";
    saveSpin.setAttribute("aria-label", "Saving");
    saveBtn.append(saveContent, saveSpin);
    foot.append(cancelBtn, saveBtn);

    form.append(body, foot);
    shell.append(head, form);
    dlg.append(shell);
    document.body.append(dlg);

    // Populate live decks asynchronously
    void fetchMemoryDecks({ apiFetch: runFetch }).then(({ decks }) => {
      const seen = new Set();
      const ordered = [];
      for (const d of decks) {
        const name = String(d?.name || "").trim();
        if (!name || seen.has(name.toLowerCase())) continue;
        seen.add(name.toLowerCase());
        ordered.push(name);
      }
      if (!seen.has(defaultDeck.toLowerCase())) {
        ordered.unshift(defaultDeck);
      }
      const prevVal = deckSelect.value;
      deckSelect.replaceChildren();
      for (const name of ordered) {
        const opt = document.createElement("option");
        opt.value = name;
        opt.textContent = name;
        deckSelect.append(opt);
      }
      const addNew = document.createElement("option");
      addNew.value = NEW_DECK_SENTINEL;
      addNew.textContent = "+ New deck…";
      deckSelect.append(addNew);
      if (prevVal === NEW_DECK_SENTINEL) {
        deckSelect.value = NEW_DECK_SENTINEL;
      } else {
        const matched = ordered.find((n) => n.toLowerCase() === defaultDeck.toLowerCase());
        deckSelect.value = matched || ordered[0] || defaultDeck;
      }
    });

    const resolveTargetDeck = () => {
      if (deckSelect.value === NEW_DECK_SENTINEL) {
        return newDeckInput.value.trim() || defaultDeck;
      }
      return deckSelect.value.trim() || defaultDeck;
    };

    const runDraft = async () => {
      if (!draftBtn) return;
      draftBtn.dataset.loading = "true";
      draftBtn.setAttribute("aria-busy", "true");
      errBanner.hidden = true;
      statusLine.hidden = false;
      statusLine.textContent = "Drafting card…";
      try {
        const deck = resolveTargetDeck();
        let draftObj = null;
        if (typeof options.draftFn === "function") {
          draftObj = await options.draftFn({
            sourceText: String(options.sourceText || ""),
            sourceHeading: String(options.sourceHeading || ""),
            deck,
          });
        } else {
          const res = await runFetch("/api/memory/draft", {
            method: "POST",
            body: {
              source_text: String(options.sourceText || ""),
              source_heading: String(options.sourceHeading || ""),
              deck_hint: deck,
            },
          });
          draftObj = res?.draft || res;
        }
        if (draftObj) {
          if (draftObj.front) frontInput.value = String(draftObj.front);
          if (draftObj.back) backInput.value = String(draftObj.back);
          if (draftObj.hint) hintInput.value = String(draftObj.hint);
          if (draftObj.card_type === "cloze" || draftObj.card_type === "basic") {
            cardType = draftObj.card_type;
            syncCardTypeUi();
          }
          statusLine.textContent = "Draft ready";
        } else {
          statusLine.hidden = true;
        }
      } catch (err) {
        statusLine.hidden = true;
        errBanner.textContent = err?.message || "Could not draft card.";
        errBanner.hidden = false;
      } finally {
        delete draftBtn.dataset.loading;
        draftBtn.removeAttribute("aria-busy");
      }
    };

    if (draftBtn) {
      draftBtn.addEventListener("click", () => {
        void runDraft();
      });
    }

    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      errBanner.hidden = true;
      const front = frontInput.value.trim();
      const back = backInput.value.trim();
      const deck = resolveTargetDeck();
      if (!front) {
        errBanner.textContent = "Enter the front of the card.";
        errBanner.hidden = false;
        focusIfFinePointer(frontInput);
        return;
      }
      if (cardType === "basic" && !back) {
        errBanner.textContent = "Enter the back answer (or switch to Cloze).";
        errBanner.hidden = false;
        focusIfFinePointer(backInput);
        return;
      }

      const tags = tagsInput.value
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean)
        .slice(0, 8);

      const payload = {
        deck,
        card_type: cardType,
        front,
        back,
        hint: hintInput.value.trim(),
        notes: notesInput.value.trim(),
        tags,
        svg_markup: keepSvg ? String(options.svgMarkup || "") : "",
        tts_dialect: String(options.ttsDialect || "").trim(),
        audio_first: Boolean(options.audioFirst),
        audio_text: String(options.audioText || "").trim(),
        source_id: String(options.sourceId || "").trim(),
        source_ref: options.sourceRef && typeof options.sourceRef === "object" ? options.sourceRef : {},
        source_label: String(options.sourceLabel || "").trim(),
        source_url: String(options.sourceUrl || "").trim(),
        source_media_id: keepSourceMedia ? String(options.sourceMediaId || "").trim() : "",
      };

      saveBtn.dataset.loading = "true";
      saveBtn.setAttribute("aria-busy", "true");
      saveBtn.disabled = true;
      try {
        let res;
        if (attachedFile) {
          const fd = new FormData();
          fd.append("payload_json", JSON.stringify(payload));
          fd.append("file", attachedFile);
          res = await runFetch("/api/memory/cards", { method: "POST", body: fd });
        } else {
          res = await runFetch("/api/memory/cards", { method: "POST", body: payload });
        }
        savedResult = res?.card || res;
        if (typeof options.onSaved === "function") {
          options.onSaved(savedResult, res);
        }
        closeDialog(dlg);

        const cardId = String(savedResult?.id || "");
        const msg = `Saved to “${deck}” in Memory.`;
        if (cardId) {
          showUndoToast(msg, {
            undoLabel: "Undo",
            onUndo: async () => {
              await runFetch(`/api/memory/cards/${encodeURIComponent(cardId)}`, {
                method: "DELETE",
              });
              if (typeof options.onUndone === "function") {
                options.onUndone(cardId);
              }
              showToast("Card removed from Memory.", { durationMs: 2200 });
            },
          });
        } else {
          showToast(msg, { tone: "ok", durationMs: 2800 });
        }
      } catch (err) {
        errBanner.textContent = err?.message || "Could not save card to Memory.";
        errBanner.hidden = false;
      } finally {
        delete saveBtn.dataset.loading;
        saveBtn.removeAttribute("aria-busy");
        saveBtn.disabled = false;
      }
    });

    dlg.addEventListener("close", () => {
      dlg.remove();
      finish(savedResult);
    });

    openDialog(dlg, { initialFocus: frontInput });

    if (options.autoDraft && hasDraftSource && !frontInput.value.trim()) {
      void runDraft();
    }
  });
}
