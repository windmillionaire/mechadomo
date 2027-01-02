/* Add / Edit Card Dialog with attachAutofillPane() and Person / Face quick preset. */

import {
  attachAutofillPane,
  closeDialog,
  flashAutofilled,
  focusIfFinePointer,
  openDialog,
  showToast,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import { $, actions, state } from "../state.js";

const NEW_DECK_VAL = "__new__";

let _editingCardId = "";
let _cardType = "basic";
let _personPreset = false;
let _pendingFile = /** @type {File | null} */ (null);
/** @type {ReturnType<typeof attachAutofillPane> | null} */
let _autofillCtrl = null;

function populateCardDecks(selectedDeck = "General") {
  const sel = $("card-deck-select");
  if (!sel) return;
  const seen = new Set();
  const names = [];
  for (const d of state.decks || []) {
    const n = String(d.name || "").trim();
    if (!n || seen.has(n.toLowerCase())) continue;
    seen.add(n.toLowerCase());
    names.push(n);
  }
  const want = String(selectedDeck || "General").trim() || "General";
  if (!seen.has(want.toLowerCase())) names.unshift(want);

  sel.replaceChildren();
  for (const n of names) {
    const opt = document.createElement("option");
    opt.value = n;
    opt.textContent = n;
    sel.append(opt);
  }
  const addOpt = document.createElement("option");
  addOpt.value = NEW_DECK_VAL;
  addOpt.textContent = "+ New deck…";
  sel.append(addOpt);

  const match = names.find((n) => n.toLowerCase() === want.toLowerCase());
  sel.value = match || names[0] || "General";
  $("card-new-deck-input").hidden = true;
  $("card-new-deck-input").value = "";
}

function syncCardTypeFields() {
  $("card-type-basic")?.setAttribute("aria-pressed", String(_cardType === "basic"));
  $("card-type-cloze")?.setAttribute("aria-pressed", String(_cardType === "cloze"));
  if (_personPreset) {
    $("card-front-label").textContent = "Who / where we met";
    $("card-front-input").placeholder = "Context or photo description...";
    $("card-back-label").textContent = "Name & key detail";
    $("card-back-input").placeholder = "Full name, role, or memorable detail...";
  } else if (_cardType === "cloze") {
    $("card-front-label").textContent = "Prompt with {{c1::answer}}";
    $("card-front-input").placeholder = "The capital of Peru is {{c1::Lima}}.";
    $("card-back-label").textContent = "Extra note (optional)";
    $("card-back-input").placeholder = "Optional context shown after reveal...";
  } else {
    $("card-front-label").textContent = "Front";
    $("card-front-input").placeholder = "Question or prompt...";
    $("card-back-label").textContent = "Back";
    $("card-back-input").placeholder = "Concise answer...";
  }
}

function setDialogMode(mode) {
  if (_autofillCtrl) {
    _autofillCtrl.setMode(mode, { animate: false });
    return;
  }
  const isAuto = mode === "autofill";
  $("card-mode-autofill")?.setAttribute("aria-pressed", String(isAuto));
  $("card-mode-manual")?.setAttribute("aria-pressed", String(!isAuto));
  $("card-autofill-pane").hidden = !isAuto;
  $("card-form").hidden = isAuto;
}

function renderExtractedBatch(extracted) {
  const host = $("card-extracted-preview");
  if (!host) return;
  host.replaceChildren();
  const cards = Array.isArray(extracted?.cards) ? extracted.cards : [];
  if (!cards.length) {
    host.hidden = true;
    return;
  }
  if (cards.length === 1) {
    const c = cards[0];
    populateCardDecks(extracted.deck || "General");
    _cardType = c.card_type === "cloze" ? "cloze" : "basic";
    syncCardTypeFields();
    $("card-front-input").value = c.front || "";
    $("card-back-input").value = c.back || "";
    $("card-hint-input").value = c.hint || "";
    $("card-notes-input").value = c.notes || "";
    $("card-tags-input").value = Array.isArray(c.tags) ? c.tags.join(", ") : "";
    setDialogMode("manual");
    flashAutofilled([$("card-front-input"), $("card-back-input")]);
    return;
  }

  host.hidden = false;
  const head = document.createElement("div");
  head.className = "row-between wrap";
  const lbl = document.createElement("strong");
  lbl.textContent = `${cards.length} cards extracted → ${extracted.deck || "General"}`;
  const saveAll = document.createElement("button");
  saveAll.type = "button";
  saveAll.className = "btn btn-primary btn-sm";
  const sSpan = document.createElement("span");
  sSpan.textContent = `Save all ${cards.length}`;
  saveAll.append(sSpan);
  saveAll.addEventListener("click", async () => {
    saveAll.disabled = true;
    try {
      await apiJson("/api/cards/bulk", {
        method: "POST",
        body: { deck: extracted.deck || "General", cards },
      });
      closeDialog($("card-dialog"));
      showToast(`Saved ${cards.length} cards to “${extracted.deck || "General"}”.`, {
        tone: "ok",
        durationMs: 2600,
      });
      await actions.refreshAll?.();
    } catch (err) {
      showToast(err?.message || "Could not save extracted cards.", { tone: "danger" });
      saveAll.disabled = false;
    }
  });
  head.append(lbl, saveAll);
  host.append(head);

  for (const c of cards) {
    const item = document.createElement("div");
    item.className = "card-row-item";
    const f = document.createElement("strong");
    f.textContent = c.front;
    const b = document.createElement("div");
    b.className = "muted tiny";
    b.textContent = c.back || "";
    item.append(f, b);
    host.append(item);
  }
}

function ensureAutofillPane() {
  if (_autofillCtrl) return;
  const dlg = /** @type {HTMLDialogElement | null} */ ($("card-dialog"));
  if (!dlg) return;
  _autofillCtrl = attachAutofillPane(dlg, {
    endpoint: "/api/cards/extract",
    mode: "manual",
    onExtracted: (data) => {
      renderExtractedBatch(data);
      const cards = Array.isArray(data?.cards) ? data.cards : [];
      if (cards.length > 1) {
        // Stay on Autofill pane when displaying a multi-card batch preview
        window.setTimeout(() => _autofillCtrl?.setMode("autofill", { animate: false }), 0);
      }
      return [$("card-front-input"), $("card-back-input")];
    },
  });
}

export function openCardDialog({ card = null, defaultDeck = "", sharePayload = null } = {}) {
  const dlg = $("card-dialog");
  if (!dlg) return;
  ensureAutofillPane();

  _editingCardId = card ? card.id : "";
  _personPreset = false;
  _pendingFile = sharePayload?.file || null;
  _cardType = card?.card_type === "cloze" ? "cloze" : "basic";

  $("card-dialog-title").textContent = card ? "Edit card" : "Add card";
  $("card-dialog-mode-bar").hidden = Boolean(card);
  $("card-preset-person")?.setAttribute("aria-pressed", "false");
  $("card-extracted-preview").hidden = true;
  $("card-extracted-preview").replaceChildren();
  $("card-form-error").hidden = true;

  const fallbackDeck =
    card?.deck ||
    defaultDeck ||
    state.decks.find((d) => d.id === state.reviewDeckFilter)?.name ||
    "General";
  populateCardDecks(fallbackDeck);

  $("card-front-input").value = card ? card.front : sharePayload?.text || "";
  $("card-back-input").value = card ? card.back : "";
  $("card-hint-input").value = card ? card.hint || "" : "";
  $("card-notes-input").value = card ? card.notes || "" : "";
  $("card-tags-input").value = card && Array.isArray(card.tags) ? card.tags.join(", ") : "";
  $("card-tts-select").value = card ? card.tts_dialect || "" : "";
  $("card-audio-first").checked = Boolean(card?.audio_first);
  $("card-media-input").value = "";

  const prevEl = $("card-media-preview");
  if (prevEl) {
    if (_pendingFile) {
      prevEl.textContent = _pendingFile.name;
      prevEl.classList.add("has-file");
    } else if (card?.has_front_media) {
      prevEl.textContent = "Front image attached";
      prevEl.classList.add("has-file");
    } else {
      prevEl.textContent = "No image";
      prevEl.classList.remove("has-file");
    }
  }

  syncCardTypeFields();
  setDialogMode("manual");
  openDialog(dlg, { initialFocus: $("card-front-input") });
}

export function initCardDialogEvents() {
  $("card-dialog-close")?.addEventListener("click", () => closeDialog($("card-dialog")));
  $("card-cancel-btn")?.addEventListener("click", () => closeDialog($("card-dialog")));
  $("card-mode-autofill")?.addEventListener("click", () => setDialogMode("autofill"));
  $("card-mode-manual")?.addEventListener("click", () => setDialogMode("manual"));

  $("card-type-basic")?.addEventListener("click", () => {
    _cardType = "basic";
    syncCardTypeFields();
  });
  $("card-type-cloze")?.addEventListener("click", () => {
    _cardType = "cloze";
    _personPreset = false;
    $("card-preset-person")?.setAttribute("aria-pressed", "false");
    syncCardTypeFields();
  });

  $("card-preset-person")?.addEventListener("click", () => {
    _personPreset = !_personPreset;
    $("card-preset-person").setAttribute("aria-pressed", String(_personPreset));
    if (_personPreset) {
      _cardType = "basic";
      populateCardDecks("People & Names");
      setDialogMode("manual");
    }
    syncCardTypeFields();
  });

  $("card-deck-select")?.addEventListener("change", (ev) => {
    const isNew = ev.target.value === NEW_DECK_VAL;
    $("card-new-deck-input").hidden = !isNew;
    if (isNew) focusIfFinePointer($("card-new-deck-input"));
  });

  $("card-media-trigger")?.addEventListener("click", () => {
    $("card-media-input")?.click();
  });

  $("card-media-input")?.addEventListener("change", (ev) => {
    const file = ev.target.files?.[0] || null;
    _pendingFile = file;
    const prevEl = $("card-media-preview");
    if (!prevEl) return;
    if (file) {
      prevEl.textContent = file.name;
      prevEl.classList.add("has-file");
    } else {
      prevEl.textContent = "No image";
      prevEl.classList.remove("has-file");
    }
  });

  $("card-form")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const errEl = $("card-form-error");
    errEl.hidden = true;
    const front = $("card-front-input").value.trim();
    const back = $("card-back-input").value.trim();
    if (!front) {
      errEl.textContent = "Enter the front of the card.";
      errEl.hidden = false;
      return;
    }
    if (_cardType === "basic" && !back) {
      errEl.textContent = "Enter the back answer (or switch to Cloze).";
      errEl.hidden = false;
      return;
    }

    const deck =
      $("card-deck-select").value === NEW_DECK_VAL
        ? $("card-new-deck-input").value.trim() || "General"
        : $("card-deck-select").value.trim() || "General";

    const payload = {
      deck,
      card_type: _cardType,
      front,
      back,
      hint: $("card-hint-input").value.trim(),
      notes: $("card-notes-input").value.trim(),
      tags: $("card-tags-input")
        .value.split(",")
        .map((t) => t.trim())
        .filter(Boolean)
        .slice(0, 8),
      tts_dialect: $("card-tts-select").value.trim(),
      audio_first: Boolean($("card-audio-first").checked),
    };

    const saveBtn = $("card-save-btn");
    saveBtn.dataset.loading = "true";
    saveBtn.disabled = true;
    try {
      if (_editingCardId) {
        await apiJson(`/api/cards/${encodeURIComponent(_editingCardId)}`, {
          method: "PATCH",
          body: payload,
        });
        if (_pendingFile) {
          const fd = new FormData();
          fd.append("file", _pendingFile);
          await apiJson(`/api/cards/${encodeURIComponent(_editingCardId)}/media/front`, {
            method: "POST",
            body: fd,
          });
        }
        showToast("Card updated.", { tone: "ok", durationMs: 2200 });
      } else if (_pendingFile) {
        const fd = new FormData();
        fd.append("payload_json", JSON.stringify(payload));
        fd.append("file", _pendingFile);
        await apiJson("/api/cards", { method: "POST", body: fd });
        showToast(`Saved card to “${deck}”.`, { tone: "ok", durationMs: 2200 });
      } else {
        await apiJson("/api/cards", { method: "POST", body: payload });
        showToast(`Saved card to “${deck}”.`, { tone: "ok", durationMs: 2200 });
      }
      closeDialog($("card-dialog"));
      await actions.refreshAll?.();
    } catch (err) {
      errEl.textContent = err?.message || "Could not save card.";
      errEl.hidden = false;
    } finally {
      delete saveBtn.dataset.loading;
      saveBtn.disabled = false;
    }
  });
}
