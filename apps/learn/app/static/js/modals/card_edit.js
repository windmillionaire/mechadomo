/* Learn — Flashcard Add/Edit Modal with Shared [ Autofill | Manual ] Pane */

import { attachAutofillPane, closeDialog, focusIfFinePointer, showToast } from "toolbox-ui";
import { apiJson } from "../api.js";
import { els } from "../dom.js";
import { appHooks, state } from "../state.js";

let _cardAutofillCtrl = null;

export function runCardAutofill() {
  return _cardAutofillCtrl?.runExtract();
}

export function openCardEditDialog(card = null, { title = "" } = {}) {
  state.editingCardId = card ? card.id : null;
  els.cardDialogTitle.textContent = title || (card ? "Edit Flashcard" : "Add Flashcard");
  els.cardFrontInput.value = card ? card.front : "";
  els.cardBackInput.value = card ? card.back : "";
  els.cardHintInput.value = card ? card.hint || "" : "";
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
      if (state.editingCardId) {
        await apiJson(`/api/cards/${encodeURIComponent(state.editingCardId)}`, {
          method: "PATCH",
          body: { front, back, hint },
        });
      } else {
        await apiJson("/api/cards", {
          method: "POST",
          body: { front, back, hint },
        });
      }
      closeDialog(els.cardEditDialog, "ok");
      await appHooks.loadReviewData();
      showToast("Flashcard saved.", { tone: "ok", durationMs: 2200 });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });
}
