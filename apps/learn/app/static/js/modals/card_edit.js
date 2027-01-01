/* Learn — Flashcard Add/Edit Modal with Shared [ Autofill | Manual ] Pane */

import { attachAutofillPane, closeDialog, focusIfFinePointer, showToast } from "toolbox-ui";
import { apiJson } from "../api.js";
import { els, makeUiIcon, renderSafeSvg } from "../dom.js";
import { appHooks, state } from "../state.js";

let _cardAutofillCtrl = null;
/** @type {any} */
let _editingCard = null;
let _clearVisual = false;

export function runCardAutofill() {
  return _cardAutofillCtrl?.runExtract();
}

function renderCardVisualAttachment() {
  const wrap = els.cardVisualWrap;
  const preview = els.cardVisualPreview;
  const btn = els.cardRemoveVisualBtn;
  const note = els.cardVisualRemovedNote;
  if (!wrap || !preview || !btn || !note) return;

  const hasVisual = Boolean(_editingCard && (_editingCard.media_url || _editingCard.svg_markup));
  if (!hasVisual) {
    wrap.hidden = true;
    preview.replaceChildren();
    note.hidden = true;
    return;
  }

  wrap.hidden = false;
  preview.replaceChildren();

  if (_clearVisual) {
    preview.hidden = true;
    note.hidden = false;
    btn.className = "btn btn-secondary btn-sm";
    const span = document.createElement("span");
    span.textContent = "Keep visual";
    btn.replaceChildren(makeUiIcon("undo"), span);
    return;
  }

  note.hidden = true;
  preview.hidden = false;
  btn.className = "btn btn-danger-ghost btn-sm";
  const span = document.createElement("span");
  span.textContent = "Remove attached visual";
  btn.replaceChildren(makeUiIcon("trash"), span);

  if (_editingCard.media_url) {
    const img = document.createElement("img");
    img.src = _editingCard.media_url;
    img.alt = _editingCard.lesson_title || "Attached card visual";
    preview.append(img);
  } else if (_editingCard.svg_markup) {
    renderSafeSvg(preview, _editingCard.svg_markup);
  }
}

export function openCardEditDialog(card = null, { title = "" } = {}) {
  _editingCard = card || null;
  _clearVisual = false;
  state.editingCardId = card ? card.id : null;
  els.cardDialogTitle.textContent = title || (card ? "Edit Flashcard" : "Add Flashcard");
  els.cardFrontInput.value = card ? card.front : "";
  els.cardBackInput.value = card ? card.back : "";
  els.cardHintInput.value = card ? card.hint || "" : "";
  renderCardVisualAttachment();
  _cardAutofillCtrl?.reset();
  _cardAutofillCtrl?.open({ mode: card ? "manual" : "autofill" });
  focusIfFinePointer(card ? els.cardFrontInput : els.cardAutofillText);
}

export function wireCardEditEvents() {
  _cardAutofillCtrl = attachAutofillPane(els.cardEditDialog, {
    endpoint: "/api/cards/draft",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      const fd = new FormData();
      if (text) fd.append("text", text);
      if (file) fd.append("file", file, file.name || "pasted-media");
      return {
        method: "POST",
        credentials: "same-origin",
        body: fd,
        signal,
      };
    },
    onExtracted: (data) => {
      const draft = data?.draft || {};
      els.cardFrontInput.value = draft.front || "";
      els.cardBackInput.value = draft.back || "";
      els.cardHintInput.value = draft.hint || "";
      return [els.cardFrontInput, els.cardBackInput, els.cardHintInput].filter(
        (el) => el && el.value.trim().length > 0,
      );
    },
  });

  els.cardRemoveVisualBtn?.addEventListener("click", () => {
    _clearVisual = !_clearVisual;
    renderCardVisualAttachment();
  });

  els.cardAutofillDropzone.addEventListener("click", (ev) => {
    if (ev.target.closest("button, input")) return;
    els.cardAutofillFile.click();
  });
  els.cardAutofillText.addEventListener("keydown", (ev) => {
    if (ev.isComposing || ev.keyCode === 229) return;
    if ((ev.metaKey || ev.ctrlKey) && ev.key === "Enter") {
      ev.preventDefault();
      runCardAutofill();
    }
  });
  els.cardEditForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (!els.cardAutofillPane.hidden) {
      runCardAutofill();
      return;
    }
    const front = els.cardFrontInput.value.trim();
    const back = els.cardBackInput.value.trim();
    const hint = els.cardHintInput.value.trim();
    if (!front || !back) return;
    try {
      let savedCard = null;
      if (state.editingCardId) {
        const body = { front, back, hint };
        if (_clearVisual) body.clear_visual = true;
        const res = await apiJson(`/api/cards/${encodeURIComponent(state.editingCardId)}`, {
          method: "PATCH",
          body,
        });
        savedCard = res.card || null;
      } else {
        const res = await apiJson("/api/cards", {
          method: "POST",
          body: { front, back, hint },
        });
        savedCard = res.card || null;
      }
      if (savedCard) {
        if (state.activeLesson && Array.isArray(state.activeLesson.cards)) {
          const idx = state.activeLesson.cards.findIndex((c) => c.id === savedCard.id);
          if (idx >= 0) {
            state.activeLesson.cards[idx] = savedCard;
            appHooks.refreshActiveLessonCues();
          }
        }
        if (state.cardsLoaded) {
          const idx = state.allCards.findIndex((c) => c.id === savedCard.id);
          if (idx >= 0) {
            state.allCards[idx] = savedCard;
          } else {
            state.allCards = [savedCard, ...state.allCards];
          }
        }
      }
      closeDialog(els.cardEditDialog, "ok");
      if (state.activeTab === "review") {
        await appHooks.loadReviewData();
      }
      showToast("Flashcard saved.", { tone: "ok", durationMs: 2200 });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });
}
