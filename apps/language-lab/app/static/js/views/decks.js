import { flushPendingUndoCommits, preserveViewportState, showToast, showUndoToast, tbIcon } from "toolbox-ui";
import { apiJson } from "../api.js";
import { $ } from "../dom.js";
import { actions, state } from "../state.js";

// ── TAB 4: DECKS & PROFILE ───────────────────────────────────────────────────

export async function loadAllCards() {
  const params = new URLSearchParams();
  const s = $("cards-search-input").value.trim();
  const d = $("cards-deck-filter").value;
  const t = $("cards-type-filter").value;
  if (s) params.set("search", s);
  if (d) params.set("deck", d);
  if (t) params.set("card_type", t);
  try {
    const data = await apiJson(`/api/cards?${params.toString()}`);
    state.allCards = data.cards || [];
    renderCardsTable();
  } catch (err) {
    showToast(err.message || "Could not load flashcards.", { tone: "danger" });
  }
}

export function renderCardsTable() {
  const scroller = document.querySelector(".workspace-main");
  const panel = $("panel-decks");
  const tableWrap = panel?.querySelector(".table-wrapper");
  const renderBody = () => {
    $("cards-total-count").textContent = String(state.allCards.length);

    const deckSel = $("cards-deck-filter");
    const curDeck = deckSel.value;
    const knownDecks = new Set((state.reviewQueue?.decks || []).map((x) => x.deck));
    for (const c of state.allCards) knownDecks.add(c.deck);
    deckSel.replaceChildren();
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = "All decks";
    deckSel.append(allOpt);
    for (const name of [...knownDecks].sort()) {
      const opt = document.createElement("option");
      opt.value = name;
      opt.textContent = name;
      opt.selected = name === curDeck;
      deckSel.append(opt);
    }

    const tbody = $("cards-table-body");
    tbody.replaceChildren();
    if (!state.allCards.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "muted";
      td.textContent = "No flashcards match the current filter.";
      tr.append(td);
      tbody.append(tr);
      return;
    }

    for (const c of state.allCards) {
      const tr = document.createElement("tr");
      if (c.suspended) tr.style.opacity = "0.55";

      const th = document.createElement("th");
      th.scope = "row";
      th.textContent = c.front;

      const tdBack = document.createElement("td");
      tdBack.dataset.label = "Target";
      tdBack.textContent = c.back;

      const tdDeck = document.createElement("td");
      tdDeck.dataset.label = "Deck";
      const dbadge = document.createElement("span");
      dbadge.className = "badge";
      dbadge.textContent = c.deck;
      tdDeck.append(dbadge);

      const tdType = document.createElement("td");
      tdType.dataset.label = "Type";
      tdType.textContent = c.card_type;

      const tdFsrs = document.createElement("td");
      tdFsrs.dataset.label = "FSRS";
      tdFsrs.className = "num muted";
      tdFsrs.textContent = c.suspended ? "Suspended" : `${c.state} · ${c.reps} reps`;

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "actions-col";
      const rowActions = document.createElement("div");
      rowActions.className = "row-actions";

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-sm";
      editBtn.dataset.focusKey = `card-edit:${c.id}`;
      const eSpan = document.createElement("span");
      eSpan.textContent = "Edit";
      editBtn.append(eSpan);
      editBtn.addEventListener("click", () => actions.openCardDialog?.(c));

      const suspBtn = document.createElement("button");
      suspBtn.type = "button";
      suspBtn.className = "btn btn-ghost btn-sm";
      suspBtn.dataset.focusKey = `card-susp:${c.id}`;
      const sSpan = document.createElement("span");
      sSpan.textContent = c.suspended ? "Resume" : "Pause";
      suspBtn.append(sSpan);
      suspBtn.addEventListener("click", async () => {
        await apiJson(`/api/cards/${encodeURIComponent(c.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ suspended: !c.suspended }),
        });
        await Promise.all([loadAllCards(), actions.loadReviewQueue?.()]);
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-danger";
      delBtn.dataset.focusKey = `card-del:${c.id}`;
      delBtn.setAttribute("aria-label", `Delete flashcard ${c.front}`);
      delBtn.append(tbIcon("close"));
      delBtn.addEventListener("click", () => scheduleDeleteCard(c));

      rowActions.append(editBtn, suspBtn, delBtn);
      tdAct.append(rowActions);
      tr.append(th, tdBack, tdDeck, tdType, tdFsrs, tdAct);
      tbody.append(tr);
    }
  };

  preserveViewportState(
    /** @type {HTMLElement | null} */ (scroller),
    () => {
      if (tableWrap) {
        preserveViewportState(/** @type {HTMLElement} */ (tableWrap), renderBody, { focusContainer: panel });
      } else {
        renderBody();
      }
    },
    { focusContainer: panel },
  );
}

export function scheduleDeleteCard(card) {
  state.allCards = state.allCards.filter((x) => x.id !== card.id);
  renderCardsTable();
  showUndoToast(`Deleted card “${card.front.slice(0, 36)}”`, {
    durationMs: 5000,
    tone: "danger",
    keepaliveUrl: `/api/cards/${encodeURIComponent(card.id)}`,
    keepaliveMethod: "DELETE",
    onUndo: () => {
      state.allCards.unshift(card);
      renderCardsTable();
    },
    onCommit: ({ keepalive } = {}) => {
      if (!keepalive) actions.loadReviewQueue?.();
    },
  });
}

export function wireDecksEvents() {
  $("add-card-btn").addEventListener("click", () => actions.openCardDialog?.(null));

  let searchDebounce = null;
  $("cards-search-input").addEventListener("input", () => {
    window.clearTimeout(searchDebounce);
    searchDebounce = window.setTimeout(loadAllCards, 180);
  });
  $("cards-deck-filter").addEventListener("change", loadAllCards);
  $("cards-type-filter").addEventListener("change", loadAllCards);

  $("profile-switcher").addEventListener("change", async (e) => {
    flushPendingUndoCommits({ keepalive: true });
    await apiJson(`/api/profiles/${encodeURIComponent(e.target.value)}/activate`, { method: "POST" });
    await actions.bootAuthenticated?.();
  });
  $("edit-profile-btn").addEventListener("click", () => actions.openProfileDialog?.("edit"));
  $("new-profile-btn").addEventListener("click", () => actions.openProfileDialog?.("new"));
  $("open-placement-btn").addEventListener("click", () => actions.openPlacementDialog?.());
  $("open-usage-btn").addEventListener("click", () => actions.openUsageDialog?.());
}
