/* Memory — Decks Manager, Card Browser & Leech Rewrite View */

import {
  closeDialog,
  confirmDialog,
  createCardActions,
  createQueryEpoch,
  openDialog,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { refreshAdvisorContext } from "../advisor.js";
import { apiJson } from "../api.js";
import { renderMemoryInlineMarkdown } from "../math.js";
import { $, actions, setCountBadge, state } from "../state.js";
import { renderInsightsCard } from "./insights.js";
import { renderClozeFront, syncDueBadges } from "./review.js";

const _decksEpoch = createQueryEpoch();
let _editingDeckId = "";
let _leechTargetCardId = "";
let _leechSuggestion = /** @type {any | null} */ (null);

function populateDialectSelect(selectEl, includeDeckDefault = false) {
  if (!selectEl) return;
  const prev = selectEl.value;
  selectEl.replaceChildren();
  const base = document.createElement("option");
  base.value = "";
  base.textContent = includeDeckDefault ? "Use deck default" : "Off";
  selectEl.append(base);
  for (const [code, label] of Object.entries(state.dialects || {})) {
    const opt = document.createElement("option");
    opt.value = code;
    opt.textContent = `${code} · ${label}`;
    selectEl.append(opt);
  }
  selectEl.value = prev;
}

export function syncDeckSelects() {
  const filterSel = $("cards-deck-filter");
  if (filterSel) {
    const prev = state.cardsDeckFilter;
    filterSel.replaceChildren();
    const totalCards = (state.decks || []).reduce((acc, d) => acc + Number(d.total_cards || 0), 0);
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = totalCards > 0 ? `All decks (${totalCards})` : "All decks";
    filterSel.append(allOpt);
    for (const d of state.decks) {
      const opt = document.createElement("option");
      opt.value = d.id;
      opt.textContent = `${d.name} (${d.total_cards})`;
      filterSel.append(opt);
    }
    filterSel.value = prev;
  }
  populateDialectSelect($("deck-tts-select"), false);
  populateDialectSelect($("card-tts-select"), true);
}

export async function loadDecksAndCards() {
  const token = _decksEpoch.next();
  const params = new URLSearchParams();
  if (state.cardsDeckFilter) params.set("deck_id", state.cardsDeckFilter);
  if (state.cardsSearch.trim()) params.set("q", state.cardsSearch.trim());
  if (state.cardsLeechOnly) params.set("only_leeches", "true");

  const insParams = new URLSearchParams();
  if (state.cardsDeckFilter) insParams.set("deck_id", state.cardsDeckFilter);

  try {
    const [decksRes, cardsRes, insRes] = await Promise.all([
      apiJson("/api/decks", { signal: token.signal }),
      apiJson(`/api/cards?${params.toString()}`, { signal: token.signal }),
      apiJson(`/api/review/insights?${insParams.toString()}`, { signal: token.signal }).catch(() => null),
    ]);
    if (!token.isCurrent()) return;
    const decks = decksRes.decks || [];
    if (state.reviewDeckFilter && !decks.some((d) => d.id === state.reviewDeckFilter)) {
      state.reviewDeckFilter = "";
      actions.syncUrlHash?.();
    }
    if (state.cardsDeckFilter && !decks.some((d) => d.id === state.cardsDeckFilter)) {
      state.cardsDeckFilter = "";
      if (decks.length > 0) {
        await loadDecksAndCards();
        return;
      }
    }
    state.decks = decks;
    state.allCards = cardsRes.cards || [];
    state.dueTotal = state.decks.reduce((acc, d) => acc + Number(d.due_total || 0), 0);
    state.totalCards = state.decks.reduce((acc, d) => acc + Number(d.active_cards || 0), 0);
    if (insRes) state.insights = insRes;
    syncDueBadges();
    setCountBadge($("cards-leech-count"), Number(state.insights?.counts?.needs_care || 0));
    syncDeckSelects();
    renderDecksGrid();
    renderInsightsCard($("decks-insights-host"), state.insights);
    renderCardsList();
    refreshAdvisorContext();
  } catch (err) {
    if (err?.name === "AbortError" || !token.isCurrent()) return;
    showToast(err?.message || "Could not load decks.", { tone: "danger" });
  }
}

export function renderDecksGrid() {
  const host = $("decks-grid");
  if (!host) return;
  host.replaceChildren();
  if (!state.decks.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state card";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Create a deck or add a card to get started.";
    empty.append(p);
    host.append(empty);
    return;
  }

  for (const d of state.decks) {
    const card = document.createElement("article");
    card.className = "deck-card";

    const head = document.createElement("div");
    head.className = "deck-card-head";
    const titleWrap = document.createElement("div");
    const title = document.createElement("div");
    title.className = "deck-card-title";
    title.textContent = d.name;
    titleWrap.append(title);
    if (d.description) {
      const desc = document.createElement("div");
      desc.className = "muted tiny";
      desc.textContent = d.description;
      titleWrap.append(desc);
    }

    head.append(titleWrap);
    card.append(head);

    const pills = document.createElement("div");
    pills.className = "row-inline wrap";
    const dueP = document.createElement("span");
    dueP.className = d.due_total > 0 ? "pill pill-accent num" : "badge num";
    dueP.textContent = `${d.due_total} due`;
    const totP = document.createElement("span");
    totP.className = "badge num";
    totP.textContent = `${d.total_cards} total`;
    pills.append(dueP, totP);
    if (d.daily_new_limit) {
      const limP = document.createElement("span");
      limP.className = "badge num";
      limP.textContent = `${d.daily_new_limit} new/day`;
      pills.append(limP);
    }
    if (d.tts_dialect) {
      const ttsP = document.createElement("span");
      ttsP.className = "badge";
      ttsP.textContent = `TTS ${d.tts_dialect}`;
      pills.append(ttsP);
    }
    card.append(pills);

    const foot = createCardActions({
      ariaLabel: `Actions for ${d.name}`,
      moreLabel: `More actions for ${d.name}`,
      primary: [
        {
          label: d.due_total > 0 ? "Review" : "Open",
          variant: d.due_total > 0 ? "primary" : "default",
          onClick: () => {
            state.reviewDeckFilter = d.id;
            actions.switchTab?.("review");
          },
        },
        {
          label: "Add card",
          icon: "plus",
          onClick: () => actions.openCardDialog?.({ defaultDeck: d.name }),
        },
      ],
      overflow: [
        {
          label: "Edit deck",
          icon: "edit",
          onSelect: () => openDeckDialog(d),
        },
        { divider: true },
        {
          label: "Delete deck",
          icon: "trash",
          tone: "danger",
          onSelect: async () => {
            const ok = await confirmDialog({
              title: "Delete deck?",
              message: `Deleting “${d.name}” permanently deletes all cards inside it.`,
              confirmLabel: "Delete deck",
              danger: true,
            });
            if (!ok) return;
            try {
              await apiJson(`/api/decks/${encodeURIComponent(d.id)}`, { method: "DELETE" });
              if (state.reviewDeckFilter === d.id) {
                state.reviewDeckFilter = "";
                actions.syncUrlHash?.();
              }
              if (state.cardsDeckFilter === d.id) {
                state.cardsDeckFilter = "";
              }
              await loadDecksAndCards();
            } catch (err) {
              showToast(err?.message || "Could not delete deck.", { tone: "danger" });
            }
          },
        },
      ],
    });
    card.append(foot);
    host.append(card);
  }
}

export function renderCardsList() {
  const host = $("cards-list");
  const countEl = $("cards-count-label");
  if (!host) return;
  if (countEl) {
    countEl.textContent = `${state.allCards.length} ${state.allCards.length === 1 ? "card" : "cards"}`;
  }
  host.replaceChildren();
  if (!state.allCards.length) {
    const hasFilter = Boolean(state.cardsSearch.trim() || state.cardsLeechOnly);
    const empty = document.createElement("div");
    empty.className = "empty-state card";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = hasFilter ? "No cards match this filter." : "No cards in this deck yet.";
    empty.append(p);
    if (!hasFilter) {
      const selectedDeckName =
        (state.decks || []).find((d) => d.id === state.cardsDeckFilter)?.name || "";
      const addBtn = document.createElement("button");
      addBtn.type = "button";
      addBtn.className = "btn btn-primary btn-sm";
      const sp = document.createElement("span");
      sp.textContent = "Add card";
      addBtn.append(tbIcon("plus", "sm"), sp);
      addBtn.addEventListener("click", () =>
        actions.openCardDialog?.(selectedDeckName ? { defaultDeck: selectedDeckName } : {}),
      );
      empty.append(addBtn);
    }
    host.append(empty);
    return;
  }

  for (const c of state.allCards) {
    const row = document.createElement("article");
    row.className = `card-row-item${c.suspended ? " is-suspended" : ""}`;
    const cardSnippet = String(c.front || "").replace(/\s+/g, " ").trim().slice(0, 48);

    const body = document.createElement("div");
    body.className = "card-row-body";

    const badges = document.createElement("div");
    badges.className = "card-row-meta";

    const dB = document.createElement("span");
    dB.className = "badge badge-deck";
    dB.textContent = c.deck;
    badges.append(dB);
    if (c.card_type === "cloze") {
      const cB = document.createElement("span");
      cB.className = "badge";
      cB.textContent = "Cloze";
      badges.append(cB);
    }
    if (c.is_leech) {
      const lB = document.createElement("span");
      lB.className = "pill pill-warn";
      lB.textContent = `${c.lapses} lapses`;
      badges.append(lB);
    }
    if (c.suspended) {
      const pB = document.createElement("span");
      pB.className = "badge badge-paused";
      pB.textContent = "Paused";
      badges.append(pB);
    }

    const front = document.createElement("div");
    front.className = "card-row-front";
    if (c.card_type === "cloze") {
      renderClozeFront(front, c.front || "", c.back || "", true);
    } else {
      renderMemoryInlineMarkdown(front, c.front || "");
    }

    body.append(badges, front);

    const backSrc = c.back || c.notes || "";
    if (backSrc) {
      const back = document.createElement("div");
      back.className = "card-row-back";
      renderMemoryInlineMarkdown(back, backSrc);
      body.append(back);
    }

    const tags = Array.isArray(c.tags) ? c.tags : [];
    if (tags.length > 0) {
      const tagRow = document.createElement("div");
      tagRow.className = "card-row-tags";
      for (const tag of tags) {
        const tB = document.createElement("span");
        tB.className = "card-tag";
        tB.textContent = `#${tag}`;
        tagRow.append(tB);
      }
      body.append(tagRow);
    }

    /** @type {import("toolbox-ui").CardPrimaryAction[]} */
    const primaryActions = [];
    if (c.is_leech) {
      const canRewrite = state.geminiConfigured;
      primaryActions.push({
        label: "Rewrite",
        icon: "robot",
        variant: "ai",
        disabled: !canRewrite,
        title: canRewrite ? "Rewrite leech card with AI" : "Requires Gemini API key",
        ariaLabel: `Rewrite card: ${cardSnippet}`,
        onClick: canRewrite ? () => void openLeechRewriteDialog(c) : null,
      });
    }
    primaryActions.push({
      label: "Edit",
      icon: "edit",
      ariaLabel: `Edit card: ${cardSnippet}`,
      onClick: () => actions.openCardDialog?.({ card: c }),
    });

    const pauseLabel = c.suspended ? "Resume" : "Pause";
    const foot = createCardActions({
      ariaLabel: `Actions for ${cardSnippet || "card"}`,
      moreLabel: `More actions for ${cardSnippet || "card"}`,
      primary: primaryActions,
      overflow: [
        {
          label: pauseLabel,
          icon: c.suspended ? "play" : "pause",
          tone: c.suspended ? "accent" : "default",
          onSelect: async () => {
            try {
              await apiJson(`/api/cards/${encodeURIComponent(c.id)}`, {
                method: "PATCH",
                body: { suspended: !c.suspended },
              });
              await loadDecksAndCards();
            } catch (err) {
              showToast(err?.message || "Could not update card.", { tone: "danger" });
            }
          },
        },
        { divider: true },
        {
          label: "Delete",
          icon: "trash",
          tone: "danger",
          onSelect: async () => {
            const ok = await confirmDialog({
              title: "Delete card?",
              message: "This permanently removes the card and its review history.",
              confirmLabel: "Delete",
              danger: true,
            });
            if (!ok) return;
            try {
              await apiJson(`/api/cards/${encodeURIComponent(c.id)}`, { method: "DELETE" });
              await loadDecksAndCards();
            } catch (err) {
              showToast(err?.message || "Could not delete card.", { tone: "danger" });
            }
          },
        },
      ],
    });
    row.append(body, foot);
    host.append(row);
  }
}

export function openDeckDialog(deck = null) {
  const dlg = $("deck-dialog");
  if (!dlg) return;
  populateDialectSelect($("deck-tts-select"), false);
  _editingDeckId = deck ? deck.id : "";
  $("deck-dialog-title").textContent = deck ? "Edit deck" : "New deck";
  $("deck-name-input").value = deck ? deck.name : "";
  $("deck-desc-input").value = deck ? deck.description || "" : "";
  $("deck-new-limit-input").value = deck && deck.daily_new_limit ? String(deck.daily_new_limit) : "";
  $("deck-tts-select").value = deck ? deck.tts_dialect || "" : "";
  $("deck-delete-btn").hidden = !deck;
  $("deck-form-error").hidden = true;
  openDialog(dlg, { initialFocus: $("deck-name-input") });
}

export async function openLeechRewriteDialog(card) {
  if (!state.geminiConfigured) return;
  const dlg = $("leech-dialog");
  const body = $("leech-dialog-body");
  const applyBtn = $("leech-apply-btn");
  if (!dlg || !body || !applyBtn) return;

  _leechTargetCardId = card.id;
  _leechSuggestion = null;
  applyBtn.hidden = true;
  body.replaceChildren();
  const loading = document.createElement("p");
  loading.className = "muted";
  loading.textContent = "Analyzing why this card keeps lapsing…";
  body.append(loading);
  openDialog(dlg);

  try {
    const res = await apiJson(`/api/cards/${encodeURIComponent(card.id)}/rewrite-leech`, {
      method: "POST",
    });
    const sug = res?.suggestion;
    if (!sug) throw new Error("No rewrite returned.");
    _leechSuggestion = sug;
    body.replaceChildren();

    const diag = document.createElement("p");
    diag.className = "muted";
    diag.textContent = sug.diagnosis || "Proposed clearer formulation:";

    const preview = document.createElement("div");
    preview.className = "card";
    preview.style.padding = "var(--space-3)";
    const fLbl = document.createElement("div");
    fLbl.className = "field-label";
    fLbl.textContent = sug.card_type === "cloze" ? "Front (Cloze)" : "Front";
    const fVal = document.createElement("p");
    fVal.textContent = sug.front;
    const bLbl = document.createElement("div");
    bLbl.className = "field-label";
    bLbl.textContent = "Back";
    const bVal = document.createElement("p");
    bVal.textContent = sug.back;
    preview.append(fLbl, fVal, bLbl, bVal);
    if (sug.hint) {
      const hVal = document.createElement("p");
      hVal.className = "muted tiny";
      hVal.textContent = `Hint: ${sug.hint}`;
      preview.append(hVal);
    }
    body.append(diag, preview);
    applyBtn.hidden = false;
  } catch (err) {
    body.replaceChildren();
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err?.message || "Could not rewrite card.";
    body.append(errP);
  }
}

export function initDecksEvents() {
  $("new-deck-btn")?.addEventListener("click", () => openDeckDialog(null));
  $("decks-add-card-btn")?.addEventListener("click", () => actions.openCardDialog?.({}));
  $("deck-dialog-close")?.addEventListener("click", () => closeDialog($("deck-dialog")));
  $("deck-cancel-btn")?.addEventListener("click", () => closeDialog($("deck-dialog")));

  $("deck-form")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const errEl = $("deck-form-error");
    errEl.hidden = true;
    const name = $("deck-name-input").value.trim();
    if (!name) return;
    const rawLim = $("deck-new-limit-input").value.trim();
    const parsedLim = rawLim ? Number.parseInt(rawLim, 10) : null;
    const body = {
      name,
      description: $("deck-desc-input").value.trim(),
      daily_new_limit: parsedLim && Number.isFinite(parsedLim) ? parsedLim : null,
      clear_daily_new_limit: !rawLim,
      tts_dialect: $("deck-tts-select").value.trim(),
    };
    try {
      if (_editingDeckId) {
        await apiJson(`/api/decks/${encodeURIComponent(_editingDeckId)}`, { method: "PATCH", body });
      } else {
        await apiJson("/api/decks", { method: "POST", body });
      }
      closeDialog($("deck-dialog"));
      await loadDecksAndCards();
    } catch (err) {
      errEl.textContent = err?.message || "Could not save deck.";
      errEl.hidden = false;
    }
  });

  $("deck-delete-btn")?.addEventListener("click", async () => {
    if (!_editingDeckId) return;
    const ok = await confirmDialog({
      title: "Delete deck?",
      message: "Deleting a deck permanently deletes all cards inside it.",
      confirmLabel: "Delete deck",
      danger: true,
    });
    if (!ok) return;
    try {
      const deletedId = _editingDeckId;
      await apiJson(`/api/decks/${encodeURIComponent(deletedId)}`, { method: "DELETE" });
      if (state.reviewDeckFilter === deletedId) {
        state.reviewDeckFilter = "";
        actions.syncUrlHash?.();
      }
      if (state.cardsDeckFilter === deletedId) {
        state.cardsDeckFilter = "";
      }
      closeDialog($("deck-dialog"));
      await loadDecksAndCards();
    } catch (err) {
      showToast(err?.message || "Could not delete deck.", { tone: "danger" });
    }
  });

  $("cards-deck-filter")?.addEventListener("change", (ev) => {
    state.cardsDeckFilter = ev.target.value;
    void loadDecksAndCards();
  });

  let searchTimer = 0;
  $("cards-search-input")?.addEventListener("input", (ev) => {
    state.cardsSearch = ev.target.value;
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(() => void loadDecksAndCards(), 180);
  });

  $("cards-leech-filter")?.addEventListener("click", () => {
    state.cardsLeechOnly = !state.cardsLeechOnly;
    $("cards-leech-filter").setAttribute("aria-pressed", String(state.cardsLeechOnly));
    void loadDecksAndCards();
  });

  $("leech-dialog-close")?.addEventListener("click", () => closeDialog($("leech-dialog")));
  $("leech-cancel-btn")?.addEventListener("click", () => closeDialog($("leech-dialog")));
  $("leech-apply-btn")?.addEventListener("click", async () => {
    if (!_leechTargetCardId || !_leechSuggestion) return;
    try {
      await apiJson(`/api/cards/${encodeURIComponent(_leechTargetCardId)}`, {
        method: "PATCH",
        body: {
          card_type: _leechSuggestion.card_type,
          front: _leechSuggestion.front,
          back: _leechSuggestion.back,
          hint: _leechSuggestion.hint || "",
        },
      });
      closeDialog($("leech-dialog"));
      await loadDecksAndCards();
    } catch (err) {
      showToast(err?.message || "Could not apply rewrite.", { tone: "danger" });
    }
  });
}
