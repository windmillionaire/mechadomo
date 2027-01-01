import {
  closeDialog,
  createQueryEpoch,
  openDialog,
  preserveViewportState,
  printSection,
  showToast,
  showUndoToast,
  sortRows,
  tbIcon,
  wireSortableTable,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import { $, setCountBadge } from "../dom.js";
import { actions, getDeckProfile, state } from "../state.js";

// ── DECK CARDS MANAGEMENT, LEITNER FILTER & PRINTABLE STUDY SHEET ────────────

const cardsEpoch = createQueryEpoch();
const LANGUAGE_LEECH_THRESHOLD = 3;

/** @type {ReturnType<typeof wireSortableTable> | null} */
let sortableCardsCtrl = null;

/**
 * Resolve deterministic 1..5 Leitner box (preferring server CORE-3 `leitner_box` field).
 * @param {Record<string, any>} card
 * @returns {number}
 */
export function leitnerBoxForCard(card) {
  const srv = Number(card?.leitner_box);
  if (Number.isInteger(srv) && srv >= 1 && srv <= 5) return srv;
  const st = String(card?.state || "new").trim().toLowerCase() || "new";
  const reps = Number(card?.reps || 0);
  if (st === "new" || reps <= 0) return 1;
  if (st === "learning" || st === "relearning") return 2;
  const intervalDays = Number(card?.interval_days || 0);
  const stability = Number(card?.stability || 0);
  const eff = intervalDays > 0 ? intervalDays : stability;
  if (eff < 4) return 2;
  if (eff < 21) return 3;
  if (eff < 60) return 4;
  return 5;
}

/**
 * Check if a card is a stubborn leech (preferring server CORE-3 `is_leech`).
 * @param {Record<string, any>} card
 * @returns {boolean}
 */
export function isCardLeech(card) {
  if (typeof card?.is_leech === "boolean") return card.is_leech;
  return Number(card?.lapses || 0) >= LANGUAGE_LEECH_THRESHOLD;
}

/**
 * Format interval days compactly for FSRS telemetry cells.
 * @param {number} intervalDays
 * @returns {string}
 */
function formatIntervalCompact(intervalDays) {
  const d = Number(intervalDays || 0);
  if (d <= 0) return "New";
  if (d < 1 / 24) return `${Math.max(1, Math.round(d * 24 * 60))}m`;
  if (d < 1) return `${Math.max(1, Math.round(d * 24))}h`;
  if (d < 14) return `${Math.max(1, Math.round(d))}d`;
  if (d < 60) {
    const w = Math.round((d / 7) * 10) / 10;
    return `${w % 1 === 0 ? Math.trunc(w) : w}w`;
  }
  const m = Math.round((d / 30) * 10) / 10;
  return `${m % 1 === 0 ? Math.trunc(m) : m}mo`;
}

/**
 * Format relative due status from `card.due_at`.
 * @param {Record<string, any>} card
 * @returns {string}
 */
export function formatRelativeDue(card) {
  if (card?.suspended) return "Paused";
  if (String(card?.state || "new").toLowerCase() === "new" || Number(card?.reps || 0) <= 0) {
    return "New";
  }
  const dueMs = Date.parse(String(card?.due_at || ""));
  if (!Number.isFinite(dueMs)) return "";
  const diffMs = dueMs - Date.now();
  if (diffMs <= 0) {
    const overdueDays = Math.floor(Math.abs(diffMs) / 86400000);
    return overdueDays >= 1 ? `Overdue ${overdueDays}d` : "Due now";
  }
  const hrs = diffMs / 3600000;
  if (hrs < 24) return `In ${Math.max(1, Math.round(hrs))}h`;
  const days = Math.round(hrs / 24);
  if (days < 14) return `In ${days}d`;
  if (days < 60) return `In ${Math.round(days / 7)}w`;
  return `In ${Math.round(days / 30)}mo`;
}

function getFilteredCards() {
  const filter = state.cardsLeitnerFilter;
  let cards = state.allCards.slice();
  if (filter) {
    cards = cards.filter((c) => {
      if (c.suspended) return false;
      if (filter === "leech") return isCardLeech(c);
      const box = leitnerBoxForCard(c);
      if (filter === "box1") return box === 1;
      if (filter === "box2") return box === 2;
      if (filter === "box3") return box === 3;
      if (filter === "box45") return box >= 4;
      return true;
    });
  }
  const sortKey = state.cardsSort?.key || "";
  if (sortKey) {
    const isNum = sortKey === "interval_days";
    cards = sortRows(cards, {
      type: isNum ? "number" : "text",
      direction: state.cardsSort.direction || "ascending",
      getValue: (c) => {
        if (sortKey === "interval_days") {
          return c.suspended ? -1 : Number(c.interval_days || 0);
        }
        return String(c[sortKey] || "");
      },
    });
  }
  return cards;
}

function activeFilterSummaryLabel() {
  const labels = {
    box1: "Box 1 · New",
    box2: "Box 2 · Learning",
    box3: "Box 3 · Reviewing",
    box45: "Box 4–5 · Mastered",
    leech: "Stubborn (3+ lapses)",
  };
  const parts = [];
  if (state.cardsLeitnerFilter && labels[state.cardsLeitnerFilter]) {
    parts.push(labels[state.cardsLeitnerFilter]);
  }
  const deckVal = $("cards-deck-filter")?.value || "";
  if (deckVal) parts.push(deckVal);
  const typeVal = $("cards-type-filter")?.value || "";
  if (typeVal) parts.push(typeVal);
  const searchVal = $("cards-search-input")?.value?.trim() || "";
  if (searchVal) parts.push(`“${searchVal}”`);
  return parts.length ? parts.join(" · ") : "All Decks";
}

function renderLeitnerStrip() {
  const strip = $("leitner-filter-strip");
  if (!strip) return;
  const activeCards = state.allCards.filter((c) => !c.suspended);
  const counts = { box1: 0, box2: 0, box3: 0, box45: 0, leech: 0 };
  for (const c of activeCards) {
    const box = leitnerBoxForCard(c);
    if (box === 1) counts.box1 += 1;
    else if (box === 2) counts.box2 += 1;
    else if (box === 3) counts.box3 += 1;
    else counts.box45 += 1;
    if (isCardLeech(c)) counts.leech += 1;
  }

  const boxes = [
    { key: "", kicker: "All Cards", shortLabel: "All", num: activeCards.length, sub: "Active", leech: false, mobileOnly: true },
    { key: "box1", kicker: "Box 1 · New", shortLabel: "New", num: counts.box1, sub: "Unseen", leech: false, mobileOnly: false },
    { key: "box2", kicker: "Box 2 · Learning", shortLabel: "Learning", num: counts.box2, sub: "< 4d interval", leech: false, mobileOnly: false },
    { key: "box3", kicker: "Box 3 · Reviewing", shortLabel: "Reviewing", num: counts.box3, sub: "4–20d interval", leech: false, mobileOnly: false },
    { key: "box45", kicker: "Box 4–5 · Mastered", shortLabel: "Mastered", num: counts.box45, sub: "21d+ solid", leech: false, mobileOnly: false },
    { key: "leech", kicker: "Stubborn", shortLabel: "Stubborn", num: counts.leech, sub: "3+ lapses", leech: true, mobileOnly: false },
  ];

  strip.replaceChildren();
  for (const b of boxes) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `leitner-box${b.leech ? " is-leech" : ""}${b.mobileOnly ? " leitner-box-all" : ""}`;
    btn.dataset.leitnerBox = b.key;
    btn.dataset.focusKey = `leitner:${b.key || "all"}`;
    btn.setAttribute("aria-pressed", String(state.cardsLeitnerFilter === b.key));

    const kicker = document.createElement("span");
    kicker.className = "leitner-kicker";
    kicker.textContent = b.kicker;

    const shortEl = document.createElement("span");
    shortEl.className = "leitner-short";
    shortEl.textContent = b.shortLabel;

    const num = document.createElement("span");
    num.className = "leitner-num num";
    num.textContent = String(b.num);

    const sub = document.createElement("span");
    sub.className = "leitner-sub";
    sub.textContent = b.sub;

    btn.append(kicker, shortEl, num, sub);
    btn.addEventListener("click", () => {
      state.cardsLeitnerFilter = b.key === "" ? "" : state.cardsLeitnerFilter === b.key ? "" : b.key;
      renderCardsTable();
    });
    strip.append(btn);
  }
}

export async function loadAllCards({ profileId = "" } = {}) {
  const token = cardsEpoch.next();
  const pid = profileId || getDeckProfile()?.id || "";
  const params = new URLSearchParams();
  if (pid) params.set("profile_id", pid);
  const s = $("cards-search-input").value.trim();
  const d = $("cards-deck-filter").value;
  const t = $("cards-type-filter").value;
  if (s) params.set("search", s);
  if (d) params.set("deck", d);
  if (t) params.set("card_type", t);
  try {
    const data = await apiJson(`/api/cards?${params.toString()}`, { signal: token.signal });
    if (!token.isCurrent()) return;
    if (pid && getDeckProfile()?.id !== pid) return;
    state.allCards = data.cards || [];
    state.allCardsProfileId = String(data.profile_id || pid || "");
    state.allCardDecks = data.decks || [];
    if (!s && !d && !t) {
      const activeCount = state.allCards.filter((c) => !c.suspended).length;
      setCountBadge($("deck-cards-count-badge"), activeCount);
    }
    renderCardsTable();
  } catch (err) {
    if (err?.name === "AbortError" || !token.isCurrent()) return;
    showToast(err.message || "Could not load flashcards.", { tone: "danger" });
  }
}

export function renderCardsTable() {
  const scroller = /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
  const panel = $("deck-cards-pane");
  const tableWrap = /** @type {HTMLElement | null} */ (panel?.querySelector(".tb-table-wrapper"));

  const renderBody = () => {
    renderLeitnerStrip();
    const visibleCards = getFilteredCards();
    $("cards-total-count").textContent = String(visibleCards.length);

    const deckSel = $("cards-deck-filter");
    const curDeck = deckSel.value;
    const knownDecks = new Set([
      ...(state.allCardDecks || []),
      ...(state.reviewQueue?.decks || []).map((x) => x.deck),
    ]);
    for (const c of state.allCards) knownDecks.add(c.deck);
    deckSel.replaceChildren();
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = "All sub-decks";
    deckSel.append(allOpt);
    for (const name of [...knownDecks].filter(Boolean).sort()) {
      const opt = document.createElement("option");
      opt.value = name;
      opt.textContent = name;
      opt.selected = name === curDeck;
      deckSel.append(opt);
    }

    const tbody = $("cards-table-body");
    tbody.replaceChildren();
    if (!visibleCards.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 5;
      td.className = "muted";
      td.textContent = "No flashcards match the current filter.";
      tr.append(td);
      tbody.append(tr);
      return;
    }

    for (const c of visibleCards) {
      const tr = document.createElement("tr");
      if (c.suspended) tr.style.opacity = "0.55";

      const th = document.createElement("th");
      th.scope = "row";
      th.className = "card-front-col";
      th.dataset.sortValue = c.front || "";
      th.textContent = c.front;

      const tdBack = document.createElement("td");
      tdBack.className = "card-back-cell";
      tdBack.dataset.label = "Target";
      tdBack.dataset.sortValue = c.back || "";
      tdBack.textContent = c.back;

      const tdDeck = document.createElement("td");
      tdDeck.className = "card-deck-col";
      tdDeck.dataset.label = "Deck & Type";
      tdDeck.dataset.sortValue = c.deck || "";
      const deckWrap = document.createElement("div");
      deckWrap.className = "card-deck-cell";
      const dbadge = document.createElement("span");
      dbadge.className = "badge";
      dbadge.textContent = c.deck;
      deckWrap.append(dbadge);
      const typeLabel = c.card_type
        ? c.card_type.charAt(0).toUpperCase() + c.card_type.slice(1)
        : "";
      if (typeLabel || c.video_id) {
        const typeMeta = document.createElement("span");
        typeMeta.className = "card-type-sub muted tiny";
        typeMeta.textContent = [typeLabel, c.video_id ? "Clip" : ""].filter(Boolean).join(" · ");
        deckWrap.append(typeMeta);
      }
      tdDeck.append(deckWrap);

      const tdFsrs = document.createElement("td");
      tdFsrs.className = "card-fsrs-col";
      tdFsrs.dataset.label = "FSRS";
      tdFsrs.dataset.sortValue = c.suspended ? "-1" : String(Number(c.interval_days || 0));
      const fsrsWrap = document.createElement("div");
      fsrsWrap.className = "fsrs-memory-cell";
      if (c.suspended) {
        const paused = document.createElement("span");
        paused.className = "badge";
        paused.textContent = "Paused";
        fsrsWrap.append(paused);
      } else {
        const box = leitnerBoxForCard(c);
        const ivBadge = document.createElement("span");
        ivBadge.className = box >= 4 ? "pill pill-ok num" : "badge num";
        ivBadge.textContent =
          box === 1
            ? "Box 1 · New"
            : `Box ${box} · ${formatIntervalCompact(c.interval_days)}`;
        fsrsWrap.append(ivBadge);

        const dueLabel = formatRelativeDue(c);
        if (dueLabel && dueLabel !== "New") {
          const dueEl = document.createElement("span");
          dueEl.className = "muted tiny num fsrs-due-label";
          dueEl.textContent = dueLabel;
          fsrsWrap.append(dueEl);
        }

        if (isCardLeech(c)) {
          const lapseBadge = document.createElement("span");
          lapseBadge.className = "pill pill-warn num";
          lapseBadge.textContent = `${c.lapses} lapses`;
          fsrsWrap.append(lapseBadge);
        }
      }
      tdFsrs.append(fsrsWrap);

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "actions-col card-actions-col";
      const rowActions = document.createElement("div");
      rowActions.className = "row-actions card-row-actions";

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-secondary btn-sm card-act-btn";
      editBtn.dataset.focusKey = `card-edit:${c.id}`;
      editBtn.setAttribute("aria-label", `Edit flashcard ${c.front}`);
      editBtn.title = "Edit card";
      const eSpan = document.createElement("span");
      eSpan.className = "card-act-label";
      eSpan.textContent = "Edit";
      editBtn.append(tbIcon("edit", "sm"), eSpan);
      editBtn.addEventListener("click", () => actions.openCardDialog?.(c));

      const suspBtn = document.createElement("button");
      suspBtn.type = "button";
      suspBtn.className = "btn btn-secondary btn-sm card-act-btn";
      suspBtn.dataset.focusKey = `card-susp:${c.id}`;
      const suspText = c.suspended ? "Resume" : "Pause";
      suspBtn.setAttribute("aria-label", `${suspText} flashcard ${c.front}`);
      suspBtn.title = `${suspText} card`;
      const sSpan = document.createElement("span");
      sSpan.className = "card-act-label";
      sSpan.textContent = suspText;
      suspBtn.append(tbIcon(c.suspended ? "check" : "bookmark", "sm"), sSpan);
      suspBtn.addEventListener("click", async () => {
        await apiJson(`/api/cards/${encodeURIComponent(c.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ suspended: !c.suspended }),
        });
        await Promise.all([loadAllCards(), actions.loadReviewQueue?.(), actions.loadProfiles?.()]);
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-danger card-del-btn";
      delBtn.dataset.focusKey = `card-del:${c.id}`;
      delBtn.setAttribute("aria-label", `Delete flashcard ${c.front}`);
      delBtn.title = "Delete card";
      delBtn.append(tbIcon("trash", "sm"));
      delBtn.addEventListener("click", () => scheduleDeleteCard(c));

      rowActions.append(editBtn, suspBtn, delBtn);
      tdAct.append(rowActions);
      tr.append(th, tdBack, tdDeck, tdFsrs, tdAct);
      tbody.append(tr);
    }
  };

  preserveViewportState(
    scroller,
    () => {
      if (tableWrap) {
        preserveViewportState(tableWrap, renderBody, { focusContainer: panel });
      } else {
        renderBody();
      }
    },
    { focusContainer: panel },
  );

  if ($("print-sheet-dialog")?.open) {
    renderPrintPreview();
  }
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
      if (!keepalive) {
        actions.loadReviewQueue?.();
        actions.loadProfiles?.();
      }
    },
  });
}

// ── Printable Fold-Over Quiz Sheet & Pocket Phrasebook (CORE-1) ──────────────

function buildPrintSheetFragment(cards, { interactive = false } = {}) {
  const frag = document.createDocumentFragment();
  const prof = getDeckProfile() || state.profile;
  const profName = prof?.name || "Language Lab";
  const format = state.printFormat === "pocket" ? "pocket" : "fold";
  const showNotes = Boolean(state.printIncludeNotes);
  const showTicks = Boolean(state.printIncludeTicks);
  const filterLabel = activeFilterSummaryLabel();

  const header = document.createElement("header");
  header.className = "tb-print-header";
  const titleEl = document.createElement("div");
  titleEl.className = "paper-title";
  titleEl.textContent =
    format === "pocket"
      ? `${profName} · Pocket Phrasebook`
      : `${profName} · Fold-Over Quiz Sheet`;
  const metaEl = document.createElement("div");
  metaEl.className = "paper-meta num";
  const dialectBits = prof
    ? [`Speak ${prof.spoken_dialect}`, `Listen ${prof.listening_dialect}`]
    : [];
  if (prof?.secondary_lang) dialectBits.push(`+${String(prof.secondary_lang).toUpperCase()}`);
  metaEl.textContent = [
    format === "pocket" ? "Fold in quarters" : filterLabel,
    dialectBits.join(" / "),
    `${cards.length} card${cards.length === 1 ? "" : "s"}`,
  ]
    .filter(Boolean)
    .join(" · ");
  header.append(titleEl, metaEl);
  frag.append(header);

  if (!cards.length) {
    const empty = document.createElement("p");
    empty.className = "paper-meta";
    empty.textContent = "No cards match the active filter. Clear a filter box to print cards.";
    frag.append(empty);
    return frag;
  }

  if (format === "fold") {
    const creaseNote = document.createElement("div");
    creaseNote.className = "fold-crease-label";
    creaseNote.textContent = "Fold paper vertically along center dashed line to self-test";
    frag.append(creaseNote);

    const colHead = document.createElement("div");
    colHead.className = "fold-sheet-head tb-print-cols-2 tb-print-cols-2-fold";
    const hLeft = document.createElement("span");
    hLeft.textContent = "Prompt / Cue";
    const hRight = document.createElement("span");
    hRight.textContent = showNotes ? "Target Phrase & Note" : "Target Phrase";
    colHead.append(hLeft, hRight);
    frag.append(colHead);

    for (const c of cards) {
      const row = document.createElement("div");
      row.className = "fold-sheet-row tb-print-cols-2 tb-print-cols-2-fold tb-print-keep";

      const left = document.createElement("div");
      left.className = "fold-prompt-cell";
      const promptStrong = document.createElement("strong");
      promptStrong.textContent = c.front;
      const promptMeta = document.createElement("div");
      promptMeta.className = "fold-submeta";
      promptMeta.textContent = [c.deck, c.voice_dialect].filter(Boolean).join(" · ");
      left.append(promptStrong, promptMeta);

      const right = document.createElement("div");
      right.className = `fold-answer-cell${interactive && state.printTestFolded ? " folded" : ""}`;
      const ansTop = document.createElement("div");
      ansTop.className = "fold-answer-top";

      const ansContent = document.createElement("div");
      ansContent.className = "fold-answer-content";
      const backStrong = document.createElement("strong");
      backStrong.textContent = c.back;
      ansContent.append(backStrong);
      if (showNotes && c.notes) {
        const noteEl = document.createElement("div");
        noteEl.className = "fold-submeta";
        noteEl.textContent = c.notes;
        ansContent.append(noteEl);
      }
      ansTop.append(ansContent);

      if (showTicks) {
        const ticks = document.createElement("div");
        ticks.className = "tick-group";
        for (let n = 1; n <= 3; n += 1) {
          if (interactive) {
            const tid = `${c.id}_${n}`;
            const checked = state.printCheckedTicks.has(tid);
            const tBtn = document.createElement("button");
            tBtn.type = "button";
            tBtn.className = "tick-btn";
            tBtn.setAttribute("aria-pressed", String(checked));
            tBtn.setAttribute("aria-label", `Recall check ${n} for ${c.front}`);
            tBtn.textContent = checked ? "✓" : "";
            tBtn.addEventListener("click", () => {
              if (state.printCheckedTicks.has(tid)) state.printCheckedTicks.delete(tid);
              else state.printCheckedTicks.add(tid);
              renderPrintPreview();
            });
            ticks.append(tBtn);
          } else {
            const box = document.createElement("span");
            box.className = "tick-box-static";
            box.setAttribute("aria-hidden", "true");
            ticks.append(box);
          }
        }
        ansTop.append(ticks);
      }

      right.append(ansTop);
      row.append(left, right);
      frag.append(row);
    }
    return frag;
  }

  // Pocket Travel Phrasebook (2-column compact cards grouped by deck)
  /** @type {Map<string, any[]>} */
  const byDeck = new Map();
  for (const c of cards) {
    const key = c.deck || "General";
    if (!byDeck.has(key)) byDeck.set(key, []);
    byDeck.get(key).push(c);
  }

  const grid = document.createElement("div");
  grid.className = "tb-print-cols-2";
  for (const [deckName, list] of byDeck.entries()) {
    const group = document.createElement("section");
    group.className = "pocket-group tb-print-keep";
    const head = document.createElement("div");
    head.className = "pocket-group-head";
    head.textContent = deckName;
    group.append(head);

    for (const c of list) {
      const row = document.createElement("div");
      row.className = "pocket-row";
      const phraseLine = document.createElement("div");
      phraseLine.className = "pocket-phrase";

      const isSign = c.card_type === "sign";
      const primaryText = isSign ? c.front : c.back;
      const glossText = isSign ? c.back : c.front;

      if (isSign) {
        const signSpan = document.createElement("span");
        signSpan.className = "pocket-sign";
        signSpan.textContent = primaryText;
        phraseLine.append(signSpan);
      } else {
        phraseLine.append(document.createTextNode(primaryText));
      }
      if (c.voice_dialect) {
        const tag = document.createElement("span");
        tag.className = "pocket-tag";
        tag.textContent = c.voice_dialect;
        phraseLine.append(tag);
      }

      const gloss = document.createElement("div");
      gloss.className = "pocket-gloss";
      gloss.textContent = showNotes && c.notes ? `${glossText} — ${c.notes}` : glossText;

      row.append(phraseLine, gloss);
      group.append(row);
    }
    grid.append(group);
  }
  frag.append(grid);
  return frag;
}

export function renderPrintPreview() {
  const host = $("print-preview-host");
  if (!host) return;
  const cards = getFilteredCards();
  const isFold = state.printFormat !== "pocket";

  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#print-format-toggle button[data-print-format]")
  ).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.printFormat === (isFold ? "fold" : "pocket")));
  });

  const foldBtn = $("print-test-fold-btn");
  if (foldBtn) {
    foldBtn.hidden = !isFold;
    const span = foldBtn.querySelector("span");
    if (span) span.textContent = state.printTestFolded ? "Unfold Answers" : "Test Fold (Hide Answers)";
  }
  const ticksWrap = $("print-opt-ticks-wrap");
  if (ticksWrap) ticksWrap.hidden = !isFold;

  const meta = $("print-sheet-meta");
  if (meta) {
    meta.textContent = `${activeFilterSummaryLabel()} · ${cards.length} card${cards.length === 1 ? "" : "s"}`;
  }

  const confirmBtn = $("print-sheet-confirm-btn");
  if (confirmBtn) confirmBtn.disabled = cards.length === 0;

  host.replaceChildren(buildPrintSheetFragment(cards, { interactive: true }));
}

function populatePrintSheetRoot() {
  const root = $("print-sheet-root");
  if (!root) return 0;
  const cards = getFilteredCards();
  root.replaceChildren(buildPrintSheetFragment(cards, { interactive: false }));
  return cards.length;
}

export async function openPrintSheetDialog() {
  const pid = getDeckProfile()?.id || state.profile?.id || "";
  if (!state.allCards.length || (pid && state.allCardsProfileId !== pid)) {
    await loadAllCards({ profileId: pid });
  }
  $("print-opt-notes")?.setAttribute("aria-checked", String(Boolean(state.printIncludeNotes)));
  $("print-opt-ticks")?.setAttribute("aria-checked", String(Boolean(state.printIncludeTicks)));
  renderPrintPreview();
  openDialog($("print-sheet-dialog"));
}

export function triggerPrintSheet() {
  const count = populatePrintSheetRoot();
  if (count === 0) {
    showToast("No cards match the active filter to print.", { tone: "warm" });
    return;
  }
  const prof = getDeckProfile() || state.profile;
  const suffix = state.printFormat === "pocket" ? "Pocket Phrasebook" : "Fold-Over Quiz";
  const docTitle = `${prof?.name || "Language Lab"} — ${suffix}`;
  closeDialog($("print-sheet-dialog"));
  window.requestAnimationFrame(() => {
    printSection("#print-sheet-root", { title: docTitle });
  });
}

export function wireDecksEvents() {
  $("add-card-btn").addEventListener("click", () => actions.openCardDialog?.(null));
  $("open-print-sheet-btn").addEventListener("click", () => {
    void openPrintSheetDialog();
  });

  sortableCardsCtrl = wireSortableTable("#cards-table", {
    domSort: true,
    onSort: ({ key, direction }) => {
      state.cardsSort = { key, direction };
      if ($("print-sheet-dialog")?.open) {
        renderPrintPreview();
      }
    },
  });

  let searchDebounce = null;
  $("cards-search-input").addEventListener("input", () => {
    window.clearTimeout(searchDebounce);
    searchDebounce = window.setTimeout(() => loadAllCards(), 180);
  });
  const syncFilterToggleState = () => {
    const toggleBtn = $("cards-filter-toggle-btn");
    if (!toggleBtn) return;
    const hasFilter = Boolean($("cards-deck-filter")?.value || $("cards-type-filter")?.value);
    toggleBtn.classList.toggle("is-filtered", hasFilter);
  };

  $("cards-filter-toggle-btn")?.addEventListener("click", () => {
    const selects = $("cards-filter-selects");
    const btn = $("cards-filter-toggle-btn");
    if (!selects || !btn) return;
    const nextOpen = !selects.classList.contains("is-open");
    selects.classList.toggle("is-open", nextOpen);
    btn.setAttribute("aria-expanded", String(nextOpen));
  });

  $("cards-deck-filter").addEventListener("change", () => {
    syncFilterToggleState();
    loadAllCards();
  });
  $("cards-type-filter").addEventListener("change", () => {
    syncFilterToggleState();
    loadAllCards();
  });

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#print-format-toggle button[data-print-format]")
  )) {
    btn.addEventListener("click", () => {
      state.printFormat = btn.dataset.printFormat === "pocket" ? "pocket" : "fold";
      if (state.printFormat === "pocket") state.printTestFolded = false;
      renderPrintPreview();
    });
  }

  $("print-test-fold-btn").addEventListener("click", () => {
    state.printTestFolded = !state.printTestFolded;
    renderPrintPreview();
  });

  $("print-opt-notes").addEventListener("click", () => {
    state.printIncludeNotes = !state.printIncludeNotes;
    $("print-opt-notes").setAttribute("aria-checked", String(state.printIncludeNotes));
    renderPrintPreview();
  });

  $("print-opt-ticks").addEventListener("click", () => {
    state.printIncludeTicks = !state.printIncludeTicks;
    $("print-opt-ticks").setAttribute("aria-checked", String(state.printIncludeTicks));
    renderPrintPreview();
  });

  $("print-sheet-confirm-btn").addEventListener("click", triggerPrintSheet);

  window.addEventListener("beforeprint", () => {
    if (!document.body.hasAttribute("data-tb-printing-section") && state.allCards.length) {
      populatePrintSheetRoot();
    }
  });
}

export function getSortableCardsController() {
  return sortableCardsCtrl;
}
