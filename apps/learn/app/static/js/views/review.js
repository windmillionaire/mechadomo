/* Learn — Offline-Capable FSRS-4.5 Review Session & Deck Browser */

import { checkServerAwake, preserveViewportState, showToast, swapPanel } from "toolbox-ui";
import { apiJson } from "../api.js";
import {
  els,
  makeUiIcon,
  queueUndoableDelete,
  renderInlineMarkdown,
  renderMarkdown,
  renderSafeSvg,
} from "../dom.js";
import { openCardEditDialog } from "../modals/card_edit.js";
import { switchTab, updateDueBadges, updateHash } from "../nav.js";
import {
  enqueuePendingReview,
  listPendingReviews,
  removePendingReview,
  setOfflineBanner,
} from "../offline.js";
import { appHooks, state } from "../state.js";

export async function syncPendingOfflineReviews({ quiet = true } = {}) {
  const pending = await listPendingReviews();
  state.pendingSyncCount = pending.length;
  setOfflineBanner(state.offlineMode);
  if (!pending.length) return;
  const awake = await checkServerAwake();
  if (!awake) {
    setOfflineBanner(true);
    return;
  }
  let synced = 0;
  for (const item of pending) {
    try {
      const { user_scope, ...payload } = item;
      await apiJson("/api/review/grade", {
        method: "POST",
        headers: { "X-Toolbox-Queue-Owner": user_scope },
        body: payload,
      });
      await removePendingReview(item.client_review_id, user_scope);
      synced += 1;
    } catch {
      break;
    }
  }
  const remaining = await listPendingReviews();
  state.pendingSyncCount = remaining.length;
  setOfflineBanner(false);
  if (synced > 0 && !quiet) {
    showToast(`Synced ${synced} offline flashcard review${synced === 1 ? "" : "s"}.`, { durationMs: 2500 });
  }
}

export async function loadReviewData({ includeUpcoming = false } = {}) {
  await syncPendingOfflineReviews({ quiet: true });
  setReviewSubView(state.reviewView);
  const qParams = new URLSearchParams();
  if (state.reviewDomainFilter) qParams.set("domain_key", state.reviewDomainFilter);
  if (includeUpcoming) qParams.set("include_upcoming", "true");

  try {
    const [queueData, cardsData] = await Promise.all([
      apiJson(`/api/review/queue?${qParams.toString()}`),
      apiJson("/api/cards"),
    ]);
    state.dueCount = queueData.due_count || 0;
    state.totalCards = queueData.total_cards || 0;
    state.reviewReviewedToday = queueData.reviewed_today || 0;
    state.reviewQueue = queueData.cards || [];
    state.reviewIndex = 0;
    state.reviewFlipped = false;
    state.allCards = cardsData.cards || [];
    updateDueBadges();
    renderReviewDomainFilters();
    renderReviewSession();
    renderDeckBrowser();
  } catch (err) {
    showToast(err.message);
  }
}

export function syncReviewDeckToggle() {
  els.reviewDeckToggleBtn.replaceChildren();
  if (state.reviewView === "browse") {
    const lbl = document.createElement("span");
    lbl.textContent = "Session";
    els.reviewDeckToggleBtn.append(makeUiIcon("arrow-left"), lbl);
  } else {
    const n = Math.max(state.totalCards || 0, state.allCards.length);
    const lbl = document.createElement("span");
    lbl.textContent = n > 0 ? `Deck (${n})` : "Deck";
    els.reviewDeckToggleBtn.append(lbl);
  }
}

export function setReviewSubView(view) {
  state.reviewView = view;
  els.reviewSessionView.hidden = view !== "session";
  els.reviewBrowseView.hidden = view !== "browse";
  syncReviewDeckToggle();
  updateHash();
}

export function renderReviewDomainFilters() {
  els.reviewDomainFilters.replaceChildren();
  const domainMap = new Map();
  for (const c of state.allCards) {
    if (!c.suspended && c.domain_key) {
      domainMap.set(c.domain_key, c.domain_name || c.domain_key);
    }
  }
  if (domainMap.size < 2 && !state.reviewDomainFilter) {
    els.reviewDomainFilters.hidden = true;
    return;
  }
  els.reviewDomainFilters.hidden = false;

  const allBtn = document.createElement("button");
  allBtn.type = "button";
  allBtn.className = "tb-chip";
  allBtn.setAttribute("aria-pressed", String(!state.reviewDomainFilter));
  const allSpan = document.createElement("span");
  allSpan.textContent = "All domains";
  allBtn.append(allSpan);
  allBtn.addEventListener("click", () => {
    state.reviewDomainFilter = "";
    loadReviewData();
  });
  els.reviewDomainFilters.append(allBtn);

  for (const [key, name] of domainMap.entries()) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    btn.setAttribute("aria-pressed", String(state.reviewDomainFilter === key));
    const span = document.createElement("span");
    span.textContent = name;
    btn.append(span);
    btn.addEventListener("click", () => {
      state.reviewDomainFilter = key;
      loadReviewData();
    });
    els.reviewDomainFilters.append(btn);
  }
}

export function renderReviewSession() {
  syncReviewDeckToggle();
  const card = state.reviewQueue[state.reviewIndex];
  if (!card) {
    els.reviewStage.hidden = true;
    els.reviewEmpty.hidden = false;
    els.reviewEmptyIcon.hidden = state.totalCards === 0;
    els.reviewEmptyTitle.textContent = state.totalCards > 0 ? "All caught up" : "No flashcards yet";
    if (state.totalCards > 0) {
      const cardWord = state.totalCards === 1 ? "card" : "cards";
      els.reviewEmptySub.textContent = `${state.reviewReviewedToday} reviewed today · ${state.totalCards} ${cardWord} saved`;
    } else {
      els.reviewEmptySub.textContent = "Tap Remember on quiz questions or Generate Cards after a lesson.";
    }
    els.practiceUpcomingBtn.hidden = state.totalCards === 0;
    return;
  }

  els.reviewEmpty.hidden = true;
  els.reviewStage.hidden = false;
  state.reviewFlipped = false;
  state.reviewShownAt = Date.now();

  els.reviewProgressLabel.textContent = `Card ${state.reviewIndex + 1} of ${state.reviewQueue.length}`;
  els.reviewCardDomain.textContent = card.lesson_title
    ? `${card.domain_name} · ${card.lesson_title}`
    : card.domain_name || "General";

  els.flashcardVisual.replaceChildren();
  if (card.media_url) {
    els.flashcardVisual.hidden = false;
    const img = document.createElement("img");
    img.src = card.media_url;
    img.alt = card.lesson_title || "Card visual";
    els.flashcardVisual.append(img);
  } else if (card.svg_markup && renderSafeSvg(els.flashcardVisual, card.svg_markup)) {
    els.flashcardVisual.hidden = false;
  } else {
    els.flashcardVisual.hidden = true;
  }

  renderInlineMarkdown(els.flashcardFront, card.front);
  els.flashcardHintWrap.hidden = !card.hint;
  els.flashcardHintText.hidden = true;
  renderInlineMarkdown(els.flashcardHintText, card.hint || "");
  els.flashcardHintBtn.hidden = !card.hint;

  renderMarkdown(els.flashcardBack, card.back);
  els.flashcardBackWrap.hidden = true;
  els.flashcardReopenLessonBtn.hidden = !card.lesson_id;
  els.reviewFlipDock.hidden = false;
  els.reviewGradeDock.hidden = true;

  const previews = card.interval_previews || {};
  els.reviewGradeDock.querySelectorAll("[data-interval-for]").forEach((span) => {
    const g = span.dataset.intervalFor;
    span.textContent = previews[g] || "";
  });
}

export function flipFlashcard() {
  if (state.reviewFlipped || !state.reviewQueue[state.reviewIndex]) return;
  state.reviewFlipped = true;
  swapPanel(
    els.reviewStage,
    () => {
      els.flashcardBackWrap.hidden = false;
      els.reviewFlipDock.hidden = true;
      els.reviewGradeDock.hidden = false;
    },
    { revealSelector: "#flashcard-back-wrap, #review-grade-dock" },
  );
}

export async function gradeCurrentCard(grade) {
  const card = state.reviewQueue[state.reviewIndex];
  if (!card || !state.reviewFlipped || state.grading) return;
  state.grading = true;
  const owner = state.user?.id || "";
  const elapsedMs = Math.max(0, Date.now() - state.reviewShownAt);
  // Reuse the request ID if both network and local persistence fail.
  card.pendingReviewId ||= `lrev_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  const payload = {
    card_id: card.id,
    grade,
    elapsed_ms: elapsedMs,
    client_review_id: card.pendingReviewId,
    reviewed_at: new Date().toISOString(),
  };

  try {
    await apiJson("/api/review/grade", {
      method: "POST",
      headers: { "X-Toolbox-Queue-Owner": owner },
      body: payload,
    });
  } catch {
    try {
      await enqueuePendingReview(payload, owner);
    } catch {
      showToast("Could not save this review. Please retry.");
      return;
    }
    state.pendingSyncCount += 1;
    setOfflineBanner(true);
  } finally {
    state.grading = false;
  }

  delete card.pendingReviewId;
  if (state.reviewQueue[state.reviewIndex] !== card) return;
  // If "Again", re-show later in the same session for immediate reinforcement
  if (grade === 1) {
    state.reviewQueue.push(card);
  } else {
    state.dueCount = Math.max(0, state.dueCount - 1);
  }
  state.reviewReviewedToday += 1;
  state.reviewIndex += 1;
  updateDueBadges();
  renderReviewSession();
}

export function renderDeckBrowser() {
  preserveViewportState(
    els.workspaceMain,
    () => {
      const q = (els.cardSearchInput.value || "").trim().toLowerCase();
      const filtered = state.allCards.filter((c) => {
        if (state.reviewDomainFilter && c.domain_key !== state.reviewDomainFilter) return false;
        if (!q) return true;
        return (
          (c.front || "").toLowerCase().includes(q) ||
          (c.back || "").toLowerCase().includes(q) ||
          (c.lesson_title || "").toLowerCase().includes(q)
        );
      });

      els.deckList.replaceChildren();
      if (!filtered.length) {
        const empty = document.createElement("p");
        empty.className = "muted";
        empty.textContent = "No matching flashcards.";
        els.deckList.append(empty);
        return;
      }

      for (const card of filtered) {
        const row = document.createElement("div");
        row.className = "deck-card-row";

        const head = document.createElement("div");
        head.className = "deck-card-head";
        const left = document.createElement("div");
        const front = document.createElement("strong");
        renderInlineMarkdown(front, card.front);
        const meta = document.createElement("div");
        meta.className = "muted tiny";
        meta.textContent = [
          card.domain_name,
          card.lesson_title,
          card.suspended ? "Suspended" : `${card.state} · ${card.reps} reps`,
        ]
          .filter(Boolean)
          .join(" · ");
        left.append(front, meta);

        const actions = document.createElement("div");
        actions.className = "deck-card-actions";
        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = "btn btn-ghost btn-sm";
        editBtn.dataset.focusKey = `deck-edit:${card.id}`;
        editBtn.textContent = "Edit";
        editBtn.addEventListener("click", () => openCardEditDialog(card));

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn btn-danger-ghost btn-sm";
        delBtn.dataset.focusKey = `deck-del:${card.id}`;
        delBtn.textContent = "Delete";
        delBtn.addEventListener("click", () => deleteCardWithUndo(card));

        actions.append(editBtn, delBtn);
        head.append(left, actions);

        const back = document.createElement("div");
        back.className = "muted tiny";
        renderInlineMarkdown(back, card.back);
        row.append(head, back);
        els.deckList.append(row);
      }
    },
    { focusContainer: els.panelReview },
  );
}

export function deleteCardWithUndo(card) {
  const prevCards = state.allCards.slice();
  state.allCards = state.allCards.filter((c) => c.id !== card.id);
  renderDeckBrowser();
  queueUndoableDelete({
    label: "Flashcard deleted.",
    commit: () => {
      fetch(`/api/cards/${encodeURIComponent(card.id)}`, {
        method: "DELETE",
        credentials: "same-origin",
        keepalive: true,
      }).catch(() => {});
    },
    undo: () => {
      state.allCards = prevCards;
      renderDeckBrowser();
    },
  });
}

export function wireReviewEvents() {
  els.reviewDeckToggleBtn.addEventListener("click", () => {
    setReviewSubView(state.reviewView === "browse" ? "session" : "browse");
  });
  els.flashcardSurface.addEventListener("click", (ev) => {
    if (ev.target.closest("button, a")) return;
    flipFlashcard();
  });
  els.flashcardSurface.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      flipFlashcard();
    }
  });
  els.revealAnswerBtn.addEventListener("click", flipFlashcard);
  els.flashcardHintBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    els.flashcardHintBtn.hidden = true;
    els.flashcardHintText.hidden = false;
  });
  els.flashcardReopenLessonBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const card = state.reviewQueue[state.reviewIndex];
    if (card?.lesson_id) appHooks.openLesson(card.lesson_id);
  });
  els.flashcardEditBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const card = state.reviewQueue[state.reviewIndex];
    if (card) openCardEditDialog(card);
  });
  els.reviewGradeDock.querySelectorAll("[data-grade]").forEach((btn) => {
    btn.addEventListener("click", () => gradeCurrentCard(Number(btn.dataset.grade)));
  });
  els.practiceUpcomingBtn.addEventListener("click", () => loadReviewData({ includeUpcoming: true }));
  els.reviewGoExploreBtn.addEventListener("click", () => switchTab("explore"));
  els.addManualCardBtn.addEventListener("click", () => openCardEditDialog(null));
  els.cardSearchInput.addEventListener("input", renderDeckBrowser);
  els.offlineSyncBtn.addEventListener("click", () => syncPendingOfflineReviews({ quiet: false }));
}
