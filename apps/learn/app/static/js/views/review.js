/* Learn — Offline-Capable FSRS-4.5 Review Session, Deck Health, Leech Care & Undo */

import {
  checkServerAwake,
  createQueryEpoch,
  preserveViewportState,
  showToast,
  showUndoToast,
  swapPanel,
} from "toolbox-ui";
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
import { scheduleScrollJumpSync, switchTab, updateDueBadges, updateHash } from "../nav.js";
import {
  enqueuePendingReview,
  listPendingReviews,
  removePendingReview,
  setOfflineBanner,
} from "../offline.js";
import { appHooks, state } from "../state.js";

const _reviewLoadEpoch = createQueryEpoch();
const _insightsEpoch = createQueryEpoch();
const LEECH_THRESHOLD = 3;
const LEITNER_SERIES = [
  { key: "1", label: "New", series: "1" },
  { key: "2", label: "Learning", series: "3" },
  { key: "3", label: "Growing", series: "4" },
  { key: "4", label: "Mature", series: "2" },
  { key: "5", label: "Mastered", series: "done" },
];

function isCardDueNow(card) {
  if (!card || card.suspended) return false;
  if (!card.due_at) return true;
  const ms = Date.parse(card.due_at);
  return Number.isNaN(ms) || ms <= Date.now();
}

function isCardLeech(card) {
  if (!card || card.suspended) return false;
  if (typeof card.is_leech === "boolean") return card.is_leech;
  return Number(card.lapses || 0) >= LEECH_THRESHOLD;
}

function formatCardDueBadge(card) {
  if (card.suspended) return { label: "Paused", cls: "badge" };
  if (isCardDueNow(card)) return { label: "Due now", cls: "pill pill-accent" };
  const dueMs = Date.parse(card.due_at || "");
  if (Number.isNaN(dueMs)) return { label: "Scheduled", cls: "badge" };
  const diffHours = Math.max(1, Math.round((dueMs - Date.now()) / 3_600_000));
  if (diffHours < 24) {
    return { label: `In ${diffHours}h`, cls: "pill pill-ok" };
  }
  const days = Math.max(1, Math.round(diffHours / 24));
  return { label: `In ${days}d`, cls: "pill pill-ok" };
}

function renderDeckHealthCard(container, insights) {
  container.replaceChildren();
  if (!insights || !insights.counts || insights.counts.total === 0) {
    container.hidden = true;
    return;
  }
  container.hidden = false;

  const forecast = Array.isArray(insights.forecast) ? insights.forecast : [];
  if (state.reviewForecastDayIdx < 0 || state.reviewForecastDayIdx >= forecast.length) {
    state.reviewForecastDayIdx = 0;
  }

  const card = document.createElement("section");
  card.className = "deck-health-card";
  card.setAttribute("aria-label", "7-day review forecast and deck health");

  const top = document.createElement("div");
  top.className = "deck-health-top";
  const kicker = document.createElement("span");
  kicker.className = "related-table-label";
  kicker.textContent = "7-Day Review Forecast";

  const sel = forecast[state.reviewForecastDayIdx] || forecast[0];
  const detail = document.createElement("span");
  detail.className = "muted tiny num";
  detail.setAttribute("aria-live", "polite");
  if (sel) {
    const overdueNote = sel.overdue > 0 ? ` (${sel.overdue} overdue)` : "";
    const dayTag = sel.day_offset === 0 ? `Today (${sel.weekday || sel.date})` : `${sel.day_label} (${sel.date})`;
    detail.textContent = `${dayTag}: ${sel.count} ${sel.count === 1 ? "card" : "cards"} due${overdueNote}`;
  }
  top.append(kicker, detail);
  card.append(top);

  if (forecast.length > 0) {
    const maxCount = Math.max(...forecast.map((d) => Number(d.count || 0)), 1);
    const grid = document.createElement("div");
    grid.className = "forecast-grid";
    grid.setAttribute("role", "group");
    grid.setAttribute("aria-label", "Daily due counts for next 7 days");

    forecast.forEach((d, idx) => {
      const count = Number(d.count || 0);
      const col = document.createElement("button");
      col.type = "button";
      col.className = `forecast-col${d.day_offset === 0 ? " is-today" : ""}`;
      col.setAttribute("aria-pressed", String(idx === state.reviewForecastDayIdx));
      col.setAttribute(
        "aria-label",
        `${d.day_label}: ${count} ${count === 1 ? "card" : "cards"} due`,
      );

      const cntEl = document.createElement("span");
      cntEl.className = "forecast-count num";
      cntEl.textContent = String(count);

      const track = document.createElement("span");
      track.className = "forecast-bar-track";
      const bar = document.createElement("span");
      bar.className = "forecast-bar";
      const hPx = count === 0 ? 4 : Math.max(8, Math.round((count / maxCount) * 48));
      bar.style.height = `${hPx}px`;
      track.append(bar);

      const dayEl = document.createElement("span");
      dayEl.className = "forecast-day";
      dayEl.textContent = d.day_label || "";

      col.append(cntEl, track, dayEl);
      col.addEventListener("click", () => {
        state.reviewForecastDayIdx = idx;
        renderReviewInsightsSlots();
      });
      grid.append(col);
    });
    card.append(grid);
  }

  // Leitner maturity stacked bar using CORE-4 .tb-stacked-bar + viz tokens
  const activeCount = Number(insights.counts.active || 0);
  const boxes = insights.leitner_boxes || {};
  if (activeCount > 0) {
    const maturityWrap = document.createElement("div");
    maturityWrap.className = "deck-maturity-wrap";

    const bar = document.createElement("div");
    bar.className = "tb-stacked-bar";
    bar.setAttribute("role", "img");
    bar.setAttribute(
      "aria-label",
      LEITNER_SERIES.map((s) => `${s.label}: ${Number(boxes[s.key] || 0)}`).join(", "),
    );
    const legend = document.createElement("div");
    legend.className = "tb-stacked-legend";

    for (const s of LEITNER_SERIES) {
      const n = Number(boxes[s.key] || 0);
      if (n <= 0) continue;
      const pct = (n / activeCount) * 100;
      const seg = document.createElement("span");
      seg.className = "tb-stacked-seg";
      seg.dataset.series = s.series;
      seg.style.setProperty("--seg", `${pct.toFixed(2)}%`);
      seg.title = `${s.label}: ${n}`;
      bar.append(seg);

      const legItem = document.createElement("span");
      legItem.className = "deck-legend-item num";
      const swatch = document.createElement("span");
      swatch.className = "deck-legend-dot";
      swatch.dataset.series = s.series;
      const txt = document.createElement("span");
      txt.textContent = `${s.label} ${n}`;
      legItem.append(swatch, txt);
      legend.append(legItem);
    }
    maturityWrap.append(bar, legend);
    card.append(maturityWrap);
  }

  // Calm factual metrics strip
  const metrics = document.createElement("div");
  metrics.className = "deck-metrics-strip";

  const addMetric = (strongText, restText) => {
    const span = document.createElement("span");
    const strong = document.createElement("strong");
    strong.className = "num";
    strong.textContent = strongText;
    span.append(strong, document.createTextNode(` ${restText}`));
    metrics.append(span);
  };

  if (insights.recall_30d && insights.recall_30d.total > 0 && insights.recall_30d.rate_pct !== null) {
    addMetric(`${insights.recall_30d.rate_pct}%`, "recalled (30d)");
  } else {
    addMetric("0", "reviews (30d)");
  }
  const stab = Number(insights.median_stability_days || 0);
  addMetric(stab > 0 ? `${stab}d` : "—", "median stability");
  addMetric(String(insights.counts.needs_care || 0), "need care");
  addMetric(String(insights.counts.paused || 0), "paused");

  card.append(metrics);
  container.append(card);
}

export function renderReviewInsightsSlots() {
  const showInEmpty =
    state.reviewView === "session" &&
    !state.reviewQueue[state.reviewIndex] &&
    state.filteredTotalCards > 0;
  if (showInEmpty) {
    renderDeckHealthCard(els.reviewEmptyInsights, state.reviewInsights);
  } else {
    els.reviewEmptyInsights.hidden = true;
    els.reviewEmptyInsights.replaceChildren();
  }

  if (state.reviewView === "browse") {
    renderDeckHealthCard(els.deckInsightsSlot, state.reviewInsights);
  } else {
    els.deckInsightsSlot.hidden = true;
    els.deckInsightsSlot.replaceChildren();
  }
}

async function refreshReviewInsights() {
  const token = _insightsEpoch.next();
  const qParams = new URLSearchParams();
  if (state.reviewDomainFilter) qParams.set("domain_key", state.reviewDomainFilter);
  try {
    const data = await apiJson(`/api/review/insights?${qParams.toString()}`);
    if (!token.isCurrent()) return;
    state.reviewInsights = data;
    renderReviewInsightsSlots();
  } catch {
    // non-fatal offline fallback
  }
}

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
  const token = _reviewLoadEpoch.next();
  await syncPendingOfflineReviews({ quiet: true });
  if (!token.isCurrent()) return;
  setReviewSubView(state.reviewView);
  const qParams = new URLSearchParams();
  if (state.reviewDomainFilter) qParams.set("domain_key", state.reviewDomainFilter);
  if (includeUpcoming) qParams.set("include_upcoming", "true");
  const insParams = new URLSearchParams();
  if (state.reviewDomainFilter) insParams.set("domain_key", state.reviewDomainFilter);

  try {
    const [queueData, cardsData, insightsData] = await Promise.all([
      apiJson(`/api/review/queue?${qParams.toString()}`),
      apiJson("/api/cards"),
      apiJson(`/api/review/insights?${insParams.toString()}`).catch(() => null),
    ]);
    if (!token.isCurrent()) return;
    state.filteredDueCount = queueData.due_count || 0;
    state.filteredTotalCards = queueData.total_cards || 0;
    if (typeof queueData.global_due_count === "number") {
      state.dueCount = queueData.global_due_count;
    } else if (!state.reviewDomainFilter) {
      state.dueCount = state.filteredDueCount;
    }
    if (typeof queueData.global_total_cards === "number") {
      state.totalCards = queueData.global_total_cards;
    } else if (!state.reviewDomainFilter) {
      state.totalCards = state.filteredTotalCards;
    }
    state.reviewReviewedToday = queueData.reviewed_today || 0;
    state.reviewQueue = queueData.cards || [];
    state.reviewIndex = 0;
    state.reviewFlipped = false;
    state.lastReviewUndo = null;
    state.allCards = cardsData.cards || [];
    state.cardsLoaded = true;
    if (insightsData) state.reviewInsights = insightsData;
    updateDueBadges();
    renderReviewDomainFilters();
    renderReviewSession();
    renderDeckBrowser();
  } catch (err) {
    if (token.isCurrent()) showToast(err.message);
  }
}

export function getDomainFilteredCards(cards = state.allCards, domainFilter = state.reviewDomainFilter) {
  return (cards || []).filter((c) => !domainFilter || c.domain_key === domainFilter);
}

export function syncReviewDeckToggle() {
  const n = state.cardsLoaded ? getDomainFilteredCards().length : state.totalCards || 0;
  if (els.reviewPanelHeading) {
    els.reviewPanelHeading.textContent =
      state.reviewView === "browse" ? (n > 0 ? `Deck (${n})` : "Deck") : "Review";
  }
  els.reviewDeckToggleBtn.replaceChildren();
  if (state.reviewView === "browse") {
    const lbl = document.createElement("span");
    lbl.textContent = "Session";
    els.reviewDeckToggleBtn.append(makeUiIcon("arrow-left"), lbl);
  } else {
    const lbl = document.createElement("span");
    lbl.textContent = n > 0 ? `Deck (${n})` : "Deck";
    els.reviewDeckToggleBtn.append(lbl);
  }
}

function syncReviewSubbarVisibility() {
  if (!els.reviewSubbar) return;
  const hasSelect = els.reviewDomainSelect && !els.reviewDomainSelect.hidden;
  const hasProgress = els.reviewProgressLeft && !els.reviewProgressLeft.hidden;
  els.reviewSubbar.hidden = !hasSelect && !hasProgress;
}

export function setReviewSubView(view) {
  state.reviewView = view;
  els.reviewSessionView.hidden = view !== "session";
  els.reviewBrowseView.hidden = view !== "browse";
  if (els.reviewProgressLeft) {
    els.reviewProgressLeft.hidden = view !== "session" || !state.reviewQueue[state.reviewIndex];
  }
  syncReviewDeckToggle();
  syncReviewSubbarVisibility();
  renderReviewInsightsSlots();
  updateHash();
  scheduleScrollJumpSync();
}

export function renderReviewDomainFilters() {
  els.reviewDomainFilters.replaceChildren();
  const domainMap = new Map();
  const domainDueCounts = new Map();
  const domainTotalCounts = new Map();
  let totalDueActive = 0;
  let totalActive = 0;
  for (const c of state.allCards) {
    if (!c.suspended && c.domain_key) {
      domainMap.set(c.domain_key, c.domain_name || c.domain_key);
      domainTotalCounts.set(c.domain_key, (domainTotalCounts.get(c.domain_key) || 0) + 1);
      totalActive += 1;
      if (isCardDueNow(c)) {
        domainDueCounts.set(c.domain_key, (domainDueCounts.get(c.domain_key) || 0) + 1);
        totalDueActive += 1;
      }
    }
  }
  if (domainMap.size < 2 && !state.reviewDomainFilter) {
    els.reviewDomainFilters.hidden = true;
    if (els.reviewDomainSelect) {
      els.reviewDomainSelect.replaceChildren();
      els.reviewDomainSelect.hidden = true;
    }
    syncReviewSubbarVisibility();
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

  if (els.reviewDomainSelect) {
    els.reviewDomainSelect.replaceChildren();
    const isSession = state.reviewView === "session";
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = isSession
      ? totalDueActive > 0
        ? `All domains (${totalDueActive} due)`
        : "All domains"
      : `All domains (${totalActive})`;
    els.reviewDomainSelect.append(allOpt);
    for (const [key, name] of domainMap.entries()) {
      const opt = document.createElement("option");
      opt.value = key;
      const cnt = isSession ? domainDueCounts.get(key) || 0 : domainTotalCounts.get(key) || 0;
      opt.textContent = cnt > 0 ? `${name} (${cnt})` : name;
      els.reviewDomainSelect.append(opt);
    }
    els.reviewDomainSelect.value = state.reviewDomainFilter || "";
    els.reviewDomainSelect.hidden = false;
  }
  syncReviewSubbarVisibility();
}

export function renderReviewSession({ keepFlipped = false } = {}) {
  syncReviewDeckToggle();
  const card = state.reviewQueue[state.reviewIndex];
  const hasUndo = Boolean(state.lastReviewUndo);
  els.reviewUndoBtn.hidden = !hasUndo;
  els.reviewEmptyUndoBtn.hidden = !hasUndo;

  if (!card) {
    els.reviewStage.hidden = true;
    els.reviewEmpty.hidden = false;
    if (els.reviewProgressLeft) els.reviewProgressLeft.hidden = true;
    syncReviewSubbarVisibility();
    const activeCount = state.filteredTotalCards;
    els.reviewEmptyIcon.hidden = activeCount === 0;
    els.reviewEmptyTitle.textContent = activeCount > 0 ? "All caught up" : "No flashcards yet";
    if (activeCount > 0) {
      const cardWord = activeCount === 1 ? "card" : "cards";
      els.reviewEmptySub.textContent = `${state.reviewReviewedToday} reviewed today · ${activeCount} ${cardWord} active`;
    } else {
      els.reviewEmptySub.textContent = "Tap Remember on sections or Generate Cards after a lesson.";
    }
    els.practiceUpcomingBtn.hidden = activeCount === 0;
    renderReviewInsightsSlots();
    scheduleScrollJumpSync();
    return;
  }

  els.reviewEmpty.hidden = true;
  els.reviewEmptyInsights.hidden = true;
  els.reviewEmptyInsights.replaceChildren();
  els.reviewStage.hidden = false;
  if (els.reviewProgressLeft) {
    els.reviewProgressLeft.hidden = state.reviewView !== "session";
  }
  syncReviewSubbarVisibility();
  state.reviewFlipped = Boolean(keepFlipped);
  state.reviewShownAt = Date.now();

  els.reviewProgressLabel.textContent = `Card ${state.reviewIndex + 1} of ${state.reviewQueue.length}`;
  els.reviewCardDomain.textContent = card.domain_name || "General";
  if (els.reviewCardLesson) {
    const lessonTitle = String(card.lesson_title || "").trim();
    els.reviewCardLesson.textContent = lessonTitle;
    els.reviewCardLesson.hidden = !lessonTitle;
  }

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
  els.flashcardBackWrap.hidden = !state.reviewFlipped;
  els.flashcardReopenLessonBtn.hidden = !card.lesson_id;
  const reopenSpan = els.flashcardReopenLessonBtn.querySelector("span");
  if (reopenSpan) {
    reopenSpan.textContent = card.section_id ? "Reopen section" : "Reopen lesson";
  }
  els.reviewFlipDock.hidden = state.reviewFlipped;
  els.reviewGradeDock.hidden = !state.reviewFlipped;

  const previews = card.interval_previews || {};
  els.reviewGradeDock.querySelectorAll("[data-interval-for]").forEach((span) => {
    const g = /** @type {HTMLElement} */ (span).dataset.intervalFor;
    span.textContent = previews[g] || "";
  });
  scheduleScrollJumpSync();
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
  const prevIndex = state.reviewIndex;
  const prevCardSnapshot = { ...card };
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

  let res = null;
  let offlineQueued = false;
  try {
    res = await apiJson("/api/review/grade", {
      method: "POST",
      headers: { "X-Toolbox-Queue-Owner": owner },
      body: payload,
    });
  } catch {
    try {
      await enqueuePendingReview(payload, owner);
    } catch {
      showToast("Could not save this review. Please retry.", { tone: "danger" });
      return;
    }
    offlineQueued = true;
    state.pendingSyncCount += 1;
    setOfflineBanner(true);
  } finally {
    state.grading = false;
  }

  delete card.pendingReviewId;
  if (state.reviewQueue[state.reviewIndex] !== card) return;

  if (res?.card && Array.isArray(state.allCards)) {
    state.allCards = state.allCards.map((c) => (c.id === res.card.id ? res.card : c));
  }

  // If "Again", re-show later in the same session for immediate reinforcement
  if (grade === 1) {
    state.reviewQueue.push(res?.card ? { ...res.card, interval_previews: card.interval_previews } : card);
  } else {
    state.dueCount = Math.max(0, state.dueCount - 1);
    state.filteredDueCount = Math.max(0, state.filteredDueCount - 1);
  }

  state.lastReviewUndo = {
    prevIndex,
    card: prevCardSnapshot,
    grade,
    wasAppended: grade === 1,
    reviewId: res?.review_id || "",
    clientReviewId: payload.client_review_id,
    offlineQueued,
  };

  state.reviewReviewedToday += 1;
  state.reviewIndex += 1;
  updateDueBadges();
  renderReviewSession();
  if (typeof renderDeckBrowser === "function") {
    renderDeckBrowser();
  }
  if (!offlineQueued && typeof refreshReviewInsights === "function") {
    refreshReviewInsights();
  }
}

export async function undoLastReview() {
  const entry = state.lastReviewUndo;
  if (!entry || state.undoingReview) return;
  state.undoingReview = true;
  els.reviewUndoBtn.disabled = true;
  els.reviewEmptyUndoBtn.disabled = true;

  try {
    let restoredCard = entry.card;
    if (entry.offlineQueued) {
      await removePendingReview(entry.clientReviewId, state.user?.id || "");
      const remaining = await listPendingReviews();
      state.pendingSyncCount = remaining.length;
      setOfflineBanner(state.offlineMode);
    } else {
      const res = await apiJson("/api/review/undo", {
        method: "POST",
        body: {
          review_id: entry.reviewId || "",
          client_review_id: entry.clientReviewId || "",
        },
      });
      if (res?.card) {
        restoredCard = res.card;
      }
    }

    if (entry.wasAppended && state.reviewQueue.length > 0) {
      state.reviewQueue.pop();
    }
    state.reviewQueue[entry.prevIndex] = restoredCard;
    state.allCards = state.allCards.map((c) => (c.id === restoredCard.id ? restoredCard : c));
    state.reviewIndex = entry.prevIndex;
    state.reviewReviewedToday = Math.max(0, state.reviewReviewedToday - 1);
    if (entry.grade !== 1) {
      state.dueCount += 1;
      state.filteredDueCount += 1;
    }
    state.lastReviewUndo = null;
    updateDueBadges();
    renderReviewSession({ keepFlipped: true });
    renderDeckBrowser();
    if (!entry.offlineQueued) {
      refreshReviewInsights();
    }
    showToast("Rating undone.", { durationMs: 2200 });
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  } finally {
    state.undoingReview = false;
    els.reviewUndoBtn.disabled = false;
    els.reviewEmptyUndoBtn.disabled = false;
  }
}

async function pauseCardInSession() {
  const card = state.reviewQueue[state.reviewIndex];
  if (!card) return;
  const removedIdx = state.reviewIndex;
  const wasDue = isCardDueNow(card);
  els.flashcardPauseBtn.disabled = true;

  try {
    const res = await apiJson(`/api/cards/${encodeURIComponent(card.id)}`, {
      method: "PATCH",
      body: { suspended: true },
    });
    const updated = res.card || { ...card, suspended: true };
    state.reviewQueue.splice(removedIdx, 1);
    state.allCards = state.allCards.map((c) => (c.id === updated.id ? updated : c));
    if (wasDue) {
      state.dueCount = Math.max(0, state.dueCount - 1);
      state.filteredDueCount = Math.max(0, state.filteredDueCount - 1);
    }
    state.totalCards = Math.max(0, state.totalCards - 1);
    state.filteredTotalCards = Math.max(0, state.filteredTotalCards - 1);
    state.lastReviewUndo = null;
    updateDueBadges();
    renderReviewSession();
    renderDeckBrowser();
    refreshReviewInsights();

    showUndoToast("Card paused.", {
      durationMs: 5000,
      undoLabel: "Resume",
      onUndo: async () => {
        try {
          const resumed = await apiJson(`/api/cards/${encodeURIComponent(card.id)}`, {
            method: "PATCH",
            body: { suspended: false },
          });
          const restored = { ...card, ...(resumed.card || { suspended: false }) };
          state.reviewQueue.splice(Math.min(removedIdx, state.reviewQueue.length), 0, restored);
          state.allCards = state.allCards.map((c) => (c.id === restored.id ? restored : c));
          if (wasDue) {
            state.dueCount += 1;
            state.filteredDueCount += 1;
          }
          state.totalCards += 1;
          state.filteredTotalCards += 1;
          updateDueBadges();
          renderReviewSession();
          renderDeckBrowser();
          refreshReviewInsights();
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      },
      onCommit: () => {},
    });
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  } finally {
    els.flashcardPauseBtn.disabled = false;
  }
}

async function toggleCardSuspendedInDeck(card) {
  const nextSuspended = !card.suspended;
  const wasDue = isCardDueNow(card);
  try {
    const res = await apiJson(`/api/cards/${encodeURIComponent(card.id)}`, {
      method: "PATCH",
      body: { suspended: nextSuspended },
    });
    const updated = res.card || { ...card, suspended: nextSuspended };
    state.allCards = state.allCards.map((c) => (c.id === updated.id ? updated : c));
    const matchesFilter = !state.reviewDomainFilter || updated.domain_key === state.reviewDomainFilter;
    if (nextSuspended) {
      state.reviewQueue = state.reviewQueue.filter((c) => c.id !== updated.id);
      if (wasDue) {
        state.dueCount = Math.max(0, state.dueCount - 1);
        if (matchesFilter) state.filteredDueCount = Math.max(0, state.filteredDueCount - 1);
      }
      state.totalCards = Math.max(0, state.totalCards - 1);
      if (matchesFilter) state.filteredTotalCards = Math.max(0, state.filteredTotalCards - 1);
    } else {
      state.totalCards += 1;
      if (matchesFilter) state.filteredTotalCards += 1;
      if (isCardDueNow(updated)) {
        state.dueCount += 1;
        if (matchesFilter) state.filteredDueCount += 1;
      }
    }
    updateDueBadges();
    renderDeckBrowser();
    refreshReviewInsights();

    showUndoToast(nextSuspended ? "Card paused." : "Card resumed.", {
      durationMs: 5000,
      undoLabel: "Undo",
      onUndo: async () => {
        try {
          const rev = await apiJson(`/api/cards/${encodeURIComponent(card.id)}`, {
            method: "PATCH",
            body: { suspended: !nextSuspended },
          });
          const reverted = rev.card || { ...card, suspended: !nextSuspended };
          state.allCards = state.allCards.map((c) => (c.id === reverted.id ? reverted : c));
          await loadReviewData();
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      },
      onCommit: () => {},
    });
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

function renderDeckTriageChips(domainCards) {
  els.deckTriageFilters.replaceChildren();
  if (!domainCards.length) {
    els.deckTriageFilters.hidden = true;
    return;
  }
  els.deckTriageFilters.hidden = false;

  const counts = {
    all: domainCards.length,
    due: domainCards.filter((c) => isCardDueNow(c)).length,
    care: domainCards.filter((c) => isCardLeech(c)).length,
    mature: domainCards.filter((c) => !c.suspended && Number(c.interval_days || 0) >= 21).length,
    paused: domainCards.filter((c) => c.suspended).length,
  };
  const defs = [
    ["all", `All (${counts.all})`],
    ["due", `Due (${counts.due})`],
    ["care", `Needs Care (${counts.care})`],
    ["mature", `Mature 21d+ (${counts.mature})`],
    ["paused", `Paused (${counts.paused})`],
  ];
  for (const [key, label] of defs) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    btn.setAttribute("aria-pressed", String(state.deckTriageFilter === key));
    const span = document.createElement("span");
    span.textContent = label;
    btn.append(span);
    btn.addEventListener("click", () => {
      state.deckTriageFilter = key;
      renderDeckBrowser();
    });
    els.deckTriageFilters.append(btn);
  }
}

export function renderDeckBrowser() {
  preserveViewportState(
    els.workspaceMain,
    () => {
      syncReviewDeckToggle();
      renderReviewInsightsSlots();
      const domainCards = getDomainFilteredCards();
      renderDeckTriageChips(domainCards);

      const q = (els.cardSearchInput.value || "").trim().toLowerCase();
      const filtered = domainCards.filter((c) => {
        if (state.deckTriageFilter === "due" && !isCardDueNow(c)) return false;
        if (state.deckTriageFilter === "care" && !isCardLeech(c)) return false;
        if (state.deckTriageFilter === "mature" && (c.suspended || Number(c.interval_days || 0) < 21)) {
          return false;
        }
        if (state.deckTriageFilter === "paused" && !c.suspended) return false;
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
        const leech = isCardLeech(card);
        const row = document.createElement("article");
        row.className = `deck-card-row${card.suspended ? " is-paused" : ""}`;

        const head = document.createElement("div");
        head.className = "deck-card-head";
        const left = document.createElement("div");
        left.className = "deck-card-left";

        const badges = document.createElement("div");
        badges.className = "deck-card-badges";
        const domBadge = document.createElement("span");
        domBadge.className = "badge";
        domBadge.textContent = card.domain_name || "General";
        badges.append(domBadge);

        const dueInfo = formatCardDueBadge(card);
        const dueBadge = document.createElement("span");
        dueBadge.className = dueInfo.cls;
        dueBadge.textContent = dueInfo.label;
        badges.append(dueBadge);

        if (leech) {
          const careBadge = document.createElement("span");
          careBadge.className = "pill pill-warm";
          careBadge.textContent = `Needs care · ${card.lapses} lapses`;
          badges.append(careBadge);
        } else if (!card.suspended) {
          const st = document.createElement("span");
          st.className = "muted tiny num";
          const ivl = Number(card.interval_days || 0);
          const ivlTxt = ivl >= 1 ? `${Math.round(ivl)}d interval` : card.state || "new";
          st.textContent = `${ivlTxt} · ${card.reps || 0} reps`;
          badges.append(st);
        }

        left.append(badges);

        if (card.lesson_title) {
          const sourceEl = document.createElement("div");
          sourceEl.className = "deck-card-source";
          sourceEl.textContent = card.lesson_title;
          left.append(sourceEl);
        }

        const front = document.createElement("strong");
        front.className = "deck-card-front";
        renderInlineMarkdown(front, card.front);
        left.append(front);

        head.append(left);

        const back = document.createElement("div");
        back.className = "deck-card-back muted";
        renderInlineMarkdown(back, card.back);

        const actions = document.createElement("div");
        actions.className = "deck-card-actions";
        const actionsLeft = document.createElement("div");
        actionsLeft.className = "deck-card-actions-left";

        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = leech ? "btn btn-ai btn-sm" : "btn btn-secondary btn-sm";
        editBtn.dataset.focusKey = `deck-edit:${card.id}`;
        if (leech) {
          editBtn.append(makeUiIcon("robot"));
        }
        const editSpan = document.createElement("span");
        editSpan.textContent = leech ? "Rewrite" : "Edit";
        editBtn.append(editSpan);
        editBtn.addEventListener("click", () =>
          openCardEditDialog(card, { title: leech ? "Rewrite Flashcard" : "Edit Flashcard" }),
        );

        const pauseBtn = document.createElement("button");
        pauseBtn.type = "button";
        pauseBtn.className = "btn btn-ghost btn-sm";
        pauseBtn.dataset.focusKey = `deck-pause:${card.id}`;
        const pauseSpan = document.createElement("span");
        pauseSpan.textContent = card.suspended ? "Resume" : "Pause";
        pauseBtn.append(pauseSpan);
        pauseBtn.addEventListener("click", () => toggleCardSuspendedInDeck(card));

        actionsLeft.append(editBtn, pauseBtn);

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn btn-danger-ghost btn-sm deck-card-del-btn";
        delBtn.dataset.focusKey = `deck-del:${card.id}`;
        delBtn.setAttribute("aria-label", "Delete flashcard");
        delBtn.title = "Delete flashcard";
        delBtn.append(makeUiIcon("trash"));
        delBtn.addEventListener("click", () => deleteCardWithUndo(card));

        actions.append(actionsLeft, delBtn);
        row.append(head, back, actions);
        els.deckList.append(row);
      }
    },
    { focusContainer: els.panelReview },
  );
}

export function deleteCardWithUndo(card) {
  const prevCards = state.allCards.slice();
  const prevQueue = state.reviewQueue.slice();
  const prevDue = state.dueCount;
  const prevTotal = state.totalCards;
  const prevFilteredDue = state.filteredDueCount;
  const prevFilteredTotal = state.filteredTotalCards;
  const wasActive = !card.suspended;
  const wasDue = isCardDueNow(card);
  const matchesFilter = !state.reviewDomainFilter || card.domain_key === state.reviewDomainFilter;

  state.allCards = state.allCards.filter((c) => c.id !== card.id);
  state.reviewQueue = state.reviewQueue.filter((c) => c.id !== card.id);
  if (wasActive) {
    state.totalCards = Math.max(0, state.totalCards - 1);
    if (matchesFilter) state.filteredTotalCards = Math.max(0, state.filteredTotalCards - 1);
  }
  if (wasDue) {
    state.dueCount = Math.max(0, state.dueCount - 1);
    if (matchesFilter) state.filteredDueCount = Math.max(0, state.filteredDueCount - 1);
  }
  updateDueBadges();
  renderDeckBrowser();
  queueUndoableDelete({
    label: "Flashcard deleted.",
    commit: () => {
      fetch(`/api/cards/${encodeURIComponent(card.id)}`, {
        method: "DELETE",
        credentials: "same-origin",
        keepalive: true,
      })
        .then(() => refreshReviewInsights())
        .catch(() => {});
    },
    undo: () => {
      state.allCards = prevCards;
      state.reviewQueue = prevQueue;
      state.dueCount = prevDue;
      state.totalCards = prevTotal;
      state.filteredDueCount = prevFilteredDue;
      state.filteredTotalCards = prevFilteredTotal;
      updateDueBadges();
      renderDeckBrowser();
    },
  });
}

export function wireReviewEvents() {
  els.reviewDeckToggleBtn.addEventListener("click", () => {
    setReviewSubView(state.reviewView === "browse" ? "session" : "browse");
    renderReviewDomainFilters();
  });
  if (els.reviewDomainSelect) {
    els.reviewDomainSelect.addEventListener("change", () => {
      state.reviewDomainFilter = els.reviewDomainSelect.value || "";
      loadReviewData();
    });
  }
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
    if (card?.lesson_id) {
      appHooks.openLesson(card.lesson_id, { sectionId: card.section_id || "" });
    }
  });
  els.flashcardEditBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const card = state.reviewQueue[state.reviewIndex];
    if (card) openCardEditDialog(card);
  });
  els.flashcardPauseBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    pauseCardInSession();
  });
  els.reviewUndoBtn.addEventListener("click", () => undoLastReview());
  els.reviewEmptyUndoBtn.addEventListener("click", () => undoLastReview());
  els.reviewGradeDock.querySelectorAll("[data-grade]").forEach((btn) => {
    btn.addEventListener("click", () => gradeCurrentCard(Number(btn.dataset.grade)));
  });
  els.practiceUpcomingBtn.addEventListener("click", () => loadReviewData({ includeUpcoming: true }));
  els.reviewGoExploreBtn.addEventListener("click", () => switchTab("explore"));
  els.addManualCardBtn.addEventListener("click", () => openCardEditDialog(null));
  els.cardSearchInput.addEventListener("input", renderDeckBrowser);
  els.offlineSyncBtn.addEventListener("click", () => syncPendingOfflineReviews({ quiet: false }));
}
