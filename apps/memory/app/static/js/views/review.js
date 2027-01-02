/* Memory — Unified All-Decks FSRS-4.5 Review Session View */

import {
  createQueryEpoch,
  safeHttpUrl,
  showToast,
  swapPanel,
  tbIcon,
} from "toolbox-ui";
import { refreshAdvisorContext } from "../advisor.js";
import { apiJson } from "../api.js";
import {
  renderMathInContainer,
  renderMemoryInlineMarkdown,
  renderMemoryMarkdown,
} from "../math.js";
import { enqueuePendingReview, removePendingReview, syncPendingReviews } from "../offline.js";
import { $, actions, renderSafeSvg, setCountBadge, state } from "../state.js";
import { renderInsightsCard } from "./insights.js";

const _queueEpoch = createQueryEpoch();

function makeKbd(label) {
  const k = document.createElement("kbd");
  k.className = "tb-kbd-hint";
  k.textContent = label;
  return k;
}

export function stopActiveAudio() {
  if (state.activeAudio) {
    try {
      state.activeAudio.pause();
    } catch {
      // ignore
    }
    state.activeAudio = null;
  }
  if (state.activeAudioUrl) {
    URL.revokeObjectURL(state.activeAudioUrl);
    state.activeAudioUrl = "";
  }
}

/**
 * Play cached native TTS WAV for a card.
 * @param {string} cardId
 * @param {"normal" | "slow"} [speed="normal"]
 * @param {HTMLButtonElement | null} [btn]
 */
export async function playCardTts(cardId, speed = "normal", btn = null) {
  if (!state.geminiConfigured) return;
  stopActiveAudio();
  if (btn) btn.dataset.loading = "true";
  try {
    const resp = await fetch(
      `/api/tts/card/${encodeURIComponent(cardId)}?speed=${encodeURIComponent(speed)}`,
      { credentials: "same-origin" },
    );
    if (!resp.ok) {
      const errData = await resp.json().catch(() => ({}));
      throw new Error(String(errData?.detail || `TTS unavailable (${resp.status})`));
    }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    state.activeAudioUrl = url;
    const audio = new Audio(url);
    state.activeAudio = audio;
    audio.addEventListener("ended", () => stopActiveAudio(), { once: true });
    await audio.play();
  } catch (err) {
    showToast(err?.message || "Could not play audio.", { tone: "danger" });
  } finally {
    if (btn) delete btn.dataset.loading;
  }
}

/**
 * Render cloze front text supporting both `{{c1::answer::hint}}` and `___` syntax.
 * @param {HTMLElement} container
 * @param {string} rawFront
 * @param {string} rawBack
 * @param {boolean} revealed
 */
export function renderClozeFront(container, rawFront, rawBack, revealed) {
  container.replaceChildren();
  const text = String(rawFront || "");
  const clozeRe = /\{\{c\d+::([^}:]+?)(?:::([^}]*))?\}\}/g;
  if (clozeRe.test(text)) {
    clozeRe.lastIndex = 0;
    let last = 0;
    let m;
    while ((m = clozeRe.exec(text)) !== null) {
      if (m.index > last) {
        container.append(document.createTextNode(text.slice(last, m.index)));
      }
      const slot = document.createElement("span");
      slot.className = revealed ? "cloze-slot filled" : "cloze-slot";
      slot.textContent = revealed ? m[1] : m[2] ? `[${m[2]}]` : "___";
      container.append(slot);
      last = m.index + m[0].length;
    }
    if (last < text.length) {
      container.append(document.createTextNode(text.slice(last)));
    }
    renderMathInContainer(container);
    return;
  }
  const blankMatch = text.match(/_{2,}/);
  if (blankMatch && blankMatch.index !== undefined) {
    const idx = blankMatch.index;
    const fill = String(rawBack || "").split(/\s+[—–-]\s+|\s*:\s*/)[0].trim() || rawBack || "___";
    if (idx > 0) container.append(document.createTextNode(text.slice(0, idx)));
    const slot = document.createElement("span");
    slot.className = revealed ? "cloze-slot filled" : "cloze-slot";
    slot.textContent = revealed ? fill : "___";
    container.append(slot);
    if (idx + blankMatch[0].length < text.length) {
      container.append(document.createTextNode(text.slice(idx + blankMatch[0].length)));
    }
    renderMathInContainer(container);
    return;
  }
  renderMemoryInlineMarkdown(container, text);
}

function findLanguageLabUrl() {
  const apps = state.bootstrap?.suite?.apps;
  if (!Array.isArray(apps)) return "";
  const lang = apps.find((a) => String(a?.key || "") === "language" && a?.url);
  return lang ? safeHttpUrl(String(lang.url)) || "" : "";
}

function spokenSnippetForCard(card) {
  if (card.audio_text) return String(card.audio_text).trim();
  const m = String(card.front || "").match(/«([^»]+)»/);
  if (m) return m[1].trim();
  return String(card.back || card.front || "").trim().slice(0, 140);
}

export function syncDueBadges() {
  setCountBadge($("tab-due-badge"), state.dueTotal);
  setCountBadge($("mobile-due-badge"), state.dueTotal);
  setCountBadge($("tab-decks-badge"), state.decks.length);
  setCountBadge($("mobile-decks-badge"), state.decks.length);
  const dueEl = $("kpi-due");
  const revEl = $("kpi-reviewed");
  const strEl = $("kpi-streak");
  if (dueEl) dueEl.textContent = String(state.dueTotal);
  if (revEl) revEl.textContent = String(state.reviewedToday);
  if (strEl) strEl.textContent = `${state.streakDays}d`;
  const undoBtn = $("review-undo-btn");
  if (undoBtn) undoBtn.hidden = !state.lastReviewUndo;
}

export async function loadReviewQueue({ includeUpcoming = false } = {}) {
  stopActiveAudio();
  const token = _queueEpoch.next();
  await syncPendingReviews({ quiet: true });
  if (!token.isCurrent()) return;

  const params = new URLSearchParams();
  if (state.reviewDeckFilter) params.set("deck_id", state.reviewDeckFilter);
  if (state.reviewSourceFilter) params.set("source_app", state.reviewSourceFilter);
  if (includeUpcoming) params.set("include_upcoming", "true");

  const insParams = new URLSearchParams();
  if (state.reviewDeckFilter) insParams.set("deck_id", state.reviewDeckFilter);

  try {
    const [queueData, insightsData] = await Promise.all([
      apiJson(`/api/review/queue?${params.toString()}`, { signal: token.signal }),
      apiJson(`/api/review/insights?${insParams.toString()}`, { signal: token.signal }).catch(() => null),
    ]);
    if (!token.isCurrent()) return;
    const decks = Array.isArray(queueData.decks) ? queueData.decks : [];
    if (state.reviewDeckFilter && !decks.some((d) => d.id === state.reviewDeckFilter)) {
      state.reviewDeckFilter = "";
      actions.syncUrlHash?.();
      if (decks.length > 0) {
        await loadReviewQueue({ includeUpcoming });
        return;
      }
    }
    state.reviewQueue = queueData.cards || [];
    state.reviewIndex = 0;
    state.reviewRevealed = false;
    state.listenPeeked = false;
    state.hintRevealed = false;
    state.cardShownAt = Date.now();
    state.dueTotal = Number(queueData.due_total || 0);
    state.queueDueCount = Number(queueData.queue_due_count || 0);
    state.totalCards = Number(queueData.total_cards || 0);
    state.reviewedToday = Number(queueData.reviewed_today || 0);
    state.streakDays = Number(queueData.streak_days || 0);
    state.decks = decks;
    if (insightsData) state.insights = insightsData;
    syncDueBadges();
    renderDeckChips();
    renderReviewStage();
    if (typeof refreshAdvisorContext === "function") refreshAdvisorContext();
  } catch (err) {
    if (err?.name === "AbortError" || !token.isCurrent()) return;
    showToast(err?.message || "Could not load review queue.", { tone: "danger" });
  }
}

export function renderDeckChips() {
  const host = $("review-deck-chips");
  if (!host) return;
  host.replaceChildren();

  const makeChip = (label, deckId, dueCount) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    btn.setAttribute("aria-pressed", String(state.reviewDeckFilter === deckId));
    const sp = document.createElement("span");
    sp.textContent = label;
    btn.append(sp);
    if (dueCount > 0) {
      const cnt = document.createElement("span");
      cnt.className = "tb-count";
      const inner = document.createElement("span");
      inner.textContent = String(dueCount);
      cnt.append(inner);
      btn.append(cnt);
    }
    btn.addEventListener("click", () => {
      state.reviewDeckFilter = deckId;
      actions.syncUrlHash?.();
      void loadReviewQueue();
    });
    host.append(btn);
  };

  makeChip("All Decks", "", state.dueTotal);
  for (const d of state.decks) {
    makeChip(d.name, d.id, Number(d.due_total || 0));
  }
}

export function renderReviewStage() {
  syncDueBadges();
  const host = $("review-card-host");
  const empty = $("review-empty");
  const insHost = $("review-insights-host");
  if (!host || !empty) return;

  const card = state.reviewQueue[state.reviewIndex];
  if (!card) {
    host.replaceChildren();
    empty.hidden = false;
    const titleEl = $("review-empty-title");
    const subEl = $("review-empty-sub");
    const upBtn = $("practice-upcoming-btn");
    const selectedDeck = state.reviewDeckFilter
      ? (state.decks || []).find((d) => d.id === state.reviewDeckFilter) || null
      : null;
    const scopedActive = selectedDeck
      ? Number(selectedDeck.active_cards ?? state.insights?.counts?.active ?? 0)
      : Number(state.totalCards || 0);
    if (titleEl) {
      titleEl.textContent =
        scopedActive > 0
          ? "All caught up"
          : selectedDeck
            ? "No active cards"
            : "No cards yet";
    }
    if (subEl) {
      subEl.textContent =
        scopedActive > 0
          ? `${state.reviewedToday} reviewed today · ${scopedActive} active ${scopedActive === 1 ? "card" : "cards"}.`
          : selectedDeck
            ? "Add a card to this deck to start reviewing."
            : "Add your first card or save one from Learn, Study, or Language.";
    }
    if (upBtn) upBtn.hidden = scopedActive === 0;
    renderInsightsCard(insHost, state.insights);
    return;
  }

  empty.hidden = true;
  if (insHost) {
    insHost.hidden = true;
    insHost.replaceChildren();
  }
  host.replaceChildren();

  const stage = document.createElement("article");
  stage.className = "flashcard-stage";

  // Structured card header: deck + card-type left, progress + edit right, quiet links sub-row
  const header = document.createElement("header");
  header.className = "flashcard-header";

  const metaRow = document.createElement("div");
  metaRow.className = "flashcard-meta-row";

  const leftBadges = document.createElement("div");
  leftBadges.className = "flashcard-meta-left";
  const deckBadge = document.createElement("span");
  deckBadge.className = "pill pill-accent flashcard-deck-pill";
  deckBadge.textContent = card.deck || "General";
  leftBadges.append(deckBadge);

  if (card.card_type === "cloze") {
    const typeB = document.createElement("span");
    typeB.className = "badge";
    typeB.textContent = "Cloze";
    leftBadges.append(typeB);
  }
  if (card.is_leech) {
    const lb = document.createElement("span");
    lb.className = "pill pill-warn";
    lb.textContent = "Needs care";
    leftBadges.append(lb);
  }
  metaRow.append(leftBadges);

  const rightControls = document.createElement("div");
  rightControls.className = "flashcard-meta-right";

  const prog = document.createElement("span");
  prog.className = "muted tiny num flashcard-progress";
  prog.textContent = `${state.reviewIndex + 1} / ${state.reviewQueue.length}`;
  prog.setAttribute(
    "aria-label",
    `Card ${state.reviewIndex + 1} of ${state.reviewQueue.length}`,
  );
  rightControls.append(prog);

  const editBtn = document.createElement("button");
  editBtn.type = "button";
  editBtn.className = "btn-icon btn-icon-ghost flashcard-edit-btn";
  editBtn.setAttribute("aria-label", "Edit card");
  editBtn.title = "Edit card";
  editBtn.append(tbIcon("edit", "sm"));
  editBtn.addEventListener("click", () => actions.openCardDialog?.({ card }));
  rightControls.append(editBtn);

  metaRow.append(rightControls);
  header.append(metaRow);

  const safeSource = safeHttpUrl(card.source_url);
  const langUrl = card.effective_tts_dialect ? findLanguageLabUrl() : "";
  if (safeSource || langUrl) {
    const linksRow = document.createElement("div");
    linksRow.className = "flashcard-links-row";

    if (safeSource) {
      const srcLink = document.createElement("a");
      srcLink.className = "flashcard-source-link";
      srcLink.href = safeSource;
      srcLink.target = "_blank";
      srcLink.rel = "noopener noreferrer";
      const rawLabel = String(card.source_label || "").trim();
      const deckName = String(card.deck || "").trim();
      const appNames = {
        "language-lab": "Language",
        language: "Language",
        learn: "Learn",
        "study-studio": "Study",
        study: "Study",
      };
      const appLabel =
        appNames[String(card.source_app || "").toLowerCase()] ||
        (card.source_app ? String(card.source_app) : "source");
      const sameAsDeck = rawLabel && deckName && rawLabel.toLowerCase() === deckName.toLowerCase();
      const srcSpan = document.createElement("span");
      srcSpan.textContent =
        rawLabel && !sameAsDeck ? rawLabel.slice(0, 32) : `Open in ${appLabel}`;
      srcLink.append(srcSpan, tbIcon("external", "sm"));
      linksRow.append(srcLink);
    }

    if (langUrl) {
      const speakLink = document.createElement("a");
      speakLink.className = "flashcard-source-link";
      const phrase = spokenSnippetForCard(card);
      speakLink.href = `${langUrl}/#tab=speak&phrase=${encodeURIComponent(phrase)}&dialect=${encodeURIComponent(card.effective_tts_dialect)}`;
      speakLink.target = "_blank";
      speakLink.rel = "noopener noreferrer";
      const spSpan = document.createElement("span");
      spSpan.textContent = "Practice speaking";
      speakLink.append(spSpan, tbIcon("external", "sm"));
      linksRow.append(speakLink);
    }

    header.append(linksRow);
  }

  stage.append(header);

  // Front visual (uploaded image or inline SVG)
  if (card.has_front_media || card.svg_markup) {
    const vis = document.createElement("div");
    vis.className = "flashcard-visual";
    if (card.has_front_media && card.front_media_url) {
      const img = document.createElement("img");
      img.src = card.front_media_url;
      img.alt = card.deck || "Card image";
      vis.append(img);
    } else if (card.svg_markup) {
      renderSafeSvg(vis, card.svg_markup);
    }
    if (vis.childElementCount > 0) stage.append(vis);
  }

  // Front prompt (Audio-First blind-listen | Cloze | Basic markdown)
  const hasTts = Boolean(card.effective_tts_dialect);
  const ttsEnabled = state.geminiConfigured;
  if (card.audio_first && hasTts) {
    const blind = document.createElement("div");
    blind.className = "blind-listen-stage";

    const bRow = document.createElement("div");
    bRow.className = "audio-action-bar";

    const playBtn = document.createElement("button");
    playBtn.type = "button";
    playBtn.className = "btn btn-primary btn-sm btn-loadable";
    playBtn.dataset.cardAudio = "normal";
    const pc = document.createElement("span");
    pc.className = "btn-content";
    const ps = document.createElement("span");
    ps.textContent = "Listen";
    pc.append(ps, makeKbd("R"));
    const pSpin = document.createElement("progress");
    pSpin.className = "tb-spinner tb-spinner-sm";
    playBtn.append(pc, pSpin);
    if (!ttsEnabled) {
      playBtn.disabled = true;
      playBtn.setAttribute("aria-disabled", "true");
      playBtn.title = "Requires Gemini API key";
    } else {
      playBtn.addEventListener("click", () => void playCardTts(card.id, "normal", playBtn));
    }

    const slowBtn = document.createElement("button");
    slowBtn.type = "button";
    slowBtn.className = "btn btn-secondary btn-sm btn-loadable";
    slowBtn.dataset.cardAudio = "slow";
    const sc = document.createElement("span");
    sc.className = "btn-content";
    const ss = document.createElement("span");
    ss.textContent = "Slow";
    sc.append(ss, makeKbd("S"));
    const sSpin = document.createElement("progress");
    sSpin.className = "tb-spinner tb-spinner-sm";
    slowBtn.append(sc, sSpin);
    if (!ttsEnabled) {
      slowBtn.disabled = true;
      slowBtn.setAttribute("aria-disabled", "true");
      slowBtn.title = "Requires Gemini API key";
    } else {
      slowBtn.addEventListener("click", () => void playCardTts(card.id, "slow", slowBtn));
    }

    const peekBtn = document.createElement("button");
    peekBtn.type = "button";
    peekBtn.className = "tb-chip";
    peekBtn.setAttribute("aria-pressed", String(state.listenPeeked || state.reviewRevealed));
    const pkSpan = document.createElement("span");
    pkSpan.textContent = state.listenPeeked || state.reviewRevealed ? "Hide text" : "Peek text";
    peekBtn.append(pkSpan);
    peekBtn.addEventListener("click", () => {
      state.listenPeeked = !state.listenPeeked;
      renderReviewStage();
    });

    bRow.append(playBtn, slowBtn, peekBtn);
    blind.append(bRow);

    const scriptEl = document.createElement("div");
    if (state.listenPeeked || state.reviewRevealed) {
      scriptEl.className = "flashcard-front";
      renderMemoryInlineMarkdown(scriptEl, card.front);
    } else {
      scriptEl.className = "muted";
      scriptEl.textContent = ttsEnabled
        ? "Listen first — text hidden until reveal."
        : "Audio requires Gemini API key — peek text or show answer.";
    }
    blind.append(scriptEl);
    stage.append(blind);
  } else {
    const frontEl = document.createElement("div");
    frontEl.className = "flashcard-front";
    if (card.card_type === "cloze") {
      renderClozeFront(frontEl, card.front, card.back, state.reviewRevealed);
    } else {
      renderMemoryInlineMarkdown(frontEl, card.front);
    }
    stage.append(frontEl);

    if (hasTts) {
      const aBar = document.createElement("div");
      aBar.className = "audio-action-bar";

      const playBtn = document.createElement("button");
      playBtn.type = "button";
      playBtn.className = "btn btn-secondary btn-sm btn-loadable";
      playBtn.dataset.cardAudio = "normal";
      const pc = document.createElement("span");
      pc.className = "btn-content";
      const ps = document.createElement("span");
      ps.textContent = "Listen";
      pc.append(ps, makeKbd("R"));
      playBtn.append(pc, document.createElement("progress"));
      playBtn.lastElementChild.className = "tb-spinner tb-spinner-sm";
      if (!ttsEnabled) {
        playBtn.disabled = true;
        playBtn.setAttribute("aria-disabled", "true");
        playBtn.title = "Requires Gemini API key";
      } else {
        playBtn.addEventListener("click", () => void playCardTts(card.id, "normal", playBtn));
      }

      const slowBtn = document.createElement("button");
      slowBtn.type = "button";
      slowBtn.className = "btn btn-secondary btn-sm btn-loadable";
      slowBtn.dataset.cardAudio = "slow";
      const sc = document.createElement("span");
      sc.className = "btn-content";
      const ss = document.createElement("span");
      ss.textContent = "Slow";
      sc.append(ss, makeKbd("S"));
      slowBtn.append(sc, document.createElement("progress"));
      slowBtn.lastElementChild.className = "tb-spinner tb-spinner-sm";
      if (!ttsEnabled) {
        slowBtn.disabled = true;
        slowBtn.setAttribute("aria-disabled", "true");
        slowBtn.title = "Requires Gemini API key";
      } else {
        slowBtn.addEventListener("click", () => void playCardTts(card.id, "slow", slowBtn));
      }

      const dialBadge = document.createElement("span");
      dialBadge.className = "muted tiny";
      dialBadge.textContent = card.effective_tts_dialect;
      aBar.append(playBtn, slowBtn, dialBadge);
      stage.append(aBar);
    }
  }

  // Optional Hint disclosure
  if (card.hint) {
    if (state.hintRevealed || state.reviewRevealed) {
      const hBox = document.createElement("div");
      hBox.className = "muted tiny";
      const strong = document.createElement("strong");
      strong.textContent = "Hint: ";
      const txt = document.createElement("span");
      renderMemoryInlineMarkdown(txt, card.hint);
      hBox.append(strong, txt);
      stage.append(hBox);
    } else {
      const hBtn = document.createElement("button");
      hBtn.type = "button";
      hBtn.className = "btn btn-ghost btn-sm";
      hBtn.style.alignSelf = "flex-start";
      const hs = document.createElement("span");
      hs.textContent = "Show hint";
      hBtn.append(hs);
      hBtn.addEventListener("click", () => {
        state.hintRevealed = true;
        renderReviewStage();
      });
      stage.append(hBtn);
    }
  }

  // Reveal button or Back + FSRS grade dock
  if (!state.reviewRevealed) {
    const revBtn = document.createElement("button");
    revBtn.type = "button";
    revBtn.id = "reveal-card-btn";
    revBtn.className = "btn btn-primary full-width";
    const rs = document.createElement("span");
    rs.textContent = "Show answer";
    revBtn.append(rs, makeKbd("Space"));
    revBtn.addEventListener("click", () => revealCard());
    stage.append(revBtn);
  } else {
    const ans = document.createElement("div");
    ans.className = "flashcard-answer tb-panel-swap";

    if (card.back) {
      const backEl = document.createElement("div");
      backEl.className = "flashcard-back-text";
      renderMemoryMarkdown(backEl, card.back);
      ans.append(backEl);
    }
    if (card.has_back_media && card.back_media_url) {
      const vis = document.createElement("div");
      vis.className = "flashcard-visual";
      const img = document.createElement("img");
      img.src = card.back_media_url;
      img.alt = "Answer image";
      vis.append(img);
      ans.append(vis);
    }
    if (card.notes) {
      const notesEl = document.createElement("div");
      notesEl.className = "flashcard-notes";
      renderMemoryInlineMarkdown(notesEl, card.notes);
      ans.append(notesEl);
    }

    const previews = card.interval_previews || { 1: "10m", 2: "12h", 3: "1d", 4: "4d" };
    const grid = document.createElement("div");
    grid.className = "fsrs-grade-grid";
    grid.setAttribute("role", "group");
    grid.setAttribute("aria-label", "Rate recall");
    /** @type {Array<[number, string]>} */
    const grades = [
      [1, "Again"],
      [2, "Hard"],
      [3, "Good"],
      [4, "Easy"],
    ];
    for (const [g, label] of grades) {
      const gb = document.createElement("button");
      gb.type = "button";
      gb.className = "grade-btn";
      gb.dataset.grade = String(g);
      const topLine = document.createElement("div");
      topLine.className = "grade-btn-head";
      const st = document.createElement("strong");
      st.textContent = label;
      topLine.append(st, makeKbd(String(g)));
      const iv = document.createElement("span");
      iv.textContent = String(previews[String(g)] || "");
      gb.append(topLine, iv);
      gb.addEventListener("click", () => void gradeCurrentCard(g));
      grid.append(gb);
    }
    ans.append(grid);
    stage.append(ans);
  }

  host.append(stage);
}

export function revealCard() {
  if (state.reviewRevealed || !state.reviewQueue[state.reviewIndex]) return;
  state.reviewRevealed = true;
  swapPanel($("review-card-host"), () => renderReviewStage());
}

/**
 * Reveal hint or peek blind-listen prompt text via Up arrow before revealing the answer.
 */
export function revealHintOrPeek() {
  const card = state.reviewQueue[state.reviewIndex];
  if (!card || state.reviewRevealed) return;
  let changed = false;
  if (card.hint && !state.hintRevealed) {
    state.hintRevealed = true;
    changed = true;
  } else if (card.audio_first && card.effective_tts_dialect && !state.listenPeeked) {
    state.listenPeeked = true;
    changed = true;
  }
  if (changed) {
    renderReviewStage();
  }
}

/**
 * Navigate unrated remaining cards in the current review session (ArrowRight skips to back, ArrowLeft brings back).
 * @param {number} delta
 */
export function stepReviewQueue(delta) {
  if (state.reviewRevealed || state.grading) return;
  const remaining = state.reviewQueue.length - state.reviewIndex;
  if (remaining <= 1) return;
  stopActiveAudio();
  if (delta > 0) {
    const [cur] = state.reviewQueue.splice(state.reviewIndex, 1);
    if (cur) state.reviewQueue.push(cur);
  } else if (delta < 0) {
    const tail = state.reviewQueue.pop();
    if (tail) state.reviewQueue.splice(state.reviewIndex, 0, tail);
  }
  state.reviewRevealed = false;
  state.listenPeeked = false;
  state.hintRevealed = false;
  state.cardShownAt = Date.now();
  swapPanel($("review-card-host"), () => renderReviewStage());
}

/**
 * Move keyboard focus across the 4 FSRS rating buttons once the answer is revealed.
 * @param {number} delta  -1 = left, 1 = right, 0 = default (Good)
 */
export function moveGradeFocus(delta) {
  if (!state.reviewRevealed) return;
  const btns = /** @type {HTMLButtonElement[]} */ (
    Array.from($("review-card-host")?.querySelectorAll(".grade-btn") || [])
  );
  if (!btns.length) return;
  const activeIdx = btns.findIndex((b) => b === document.activeElement);
  let nextIdx;
  if (activeIdx < 0) {
    // Default anchor is Good (index 2): ArrowLeft -> Hard, ArrowRight -> Easy, ArrowDown -> Good
    const base = Math.min(2, btns.length - 1);
    nextIdx = delta === 0 ? base : (base + delta + btns.length) % btns.length;
  } else {
    nextIdx = (activeIdx + delta + btns.length) % btns.length;
  }
  btns[nextIdx]?.focus({ preventScroll: true });
}

export async function gradeCurrentCard(grade) {
  const card = state.reviewQueue[state.reviewIndex];
  if (!card || !state.reviewRevealed || state.grading) return;
  state.grading = true;
  stopActiveAudio();

  const prevIndex = state.reviewIndex;
  const prevCard = { ...card };
  const owner = String(state.user?.id || "");
  const elapsedMs = Math.max(0, Date.now() - state.cardShownAt);
  const clientReviewId =
    card._pendingReviewId || `mrev_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  card._pendingReviewId = clientReviewId;
  const payload = {
    card_id: card.id,
    grade,
    elapsed_ms: elapsedMs,
    client_review_id: clientReviewId,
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
      offlineQueued = true;
    } catch {
      showToast("Could not save review. Please retry.", { tone: "danger" });
      state.grading = false;
      return;
    }
  } finally {
    state.grading = false;
  }
  delete card._pendingReviewId;

  const wasAppended = grade === 1;
  if (wasAppended) {
    state.reviewQueue.push(res?.card ? { ...res.card } : card);
  } else {
    state.dueTotal = Math.max(0, state.dueTotal - 1);
    const dk = state.decks.find((d) => d.id === card.deck_id);
    if (dk && dk.due_total > 0) dk.due_total -= 1;
  }

  state.lastReviewUndo = {
    prevIndex,
    card: prevCard,
    grade,
    wasAppended,
    reviewId: res?.review_id || "",
    clientReviewId,
    offlineQueued,
  };
  state.reviewedToday += 1;
  state.reviewIndex += 1;
  state.reviewRevealed = false;
  state.listenPeeked = false;
  state.hintRevealed = false;
  state.cardShownAt = Date.now();
  renderDeckChips();
  renderReviewStage();
  if (typeof refreshAdvisorContext === "function") refreshAdvisorContext();
}

export async function undoLastReview() {
  const entry = state.lastReviewUndo;
  if (!entry) return;
  try {
    let restored = entry.card;
    if (entry.offlineQueued) {
      await removePendingReview(entry.clientReviewId);
    } else {
      const res = await apiJson("/api/review/undo", {
        method: "POST",
        body: {
          review_id: entry.reviewId,
          client_review_id: entry.clientReviewId,
        },
      });
      if (res?.card) restored = res.card;
    }
    if (entry.wasAppended && state.reviewQueue.length > 0) {
      state.reviewQueue.pop();
    } else {
      state.dueTotal += 1;
      const dk = state.decks.find((d) => d.id === restored.deck_id);
      if (dk) dk.due_total += 1;
    }
    state.reviewQueue[entry.prevIndex] = restored;
    state.reviewIndex = entry.prevIndex;
    state.reviewedToday = Math.max(0, state.reviewedToday - 1);
    state.reviewRevealed = true;
    state.lastReviewUndo = null;
    renderDeckChips();
    renderReviewStage();
    if (typeof refreshAdvisorContext === "function") refreshAdvisorContext();
  } catch (err) {
    showToast(err?.message || "Could not undo rating.", { tone: "danger" });
  }
}

/** @param {"normal" | "slow"} [speed="normal"] */
export function playCurrentCardAudio(speed = "normal") {
  if (!state.geminiConfigured) return;
  const card = state.reviewQueue[state.reviewIndex];
  if (!card || !card.effective_tts_dialect) return;
  const btn = /** @type {HTMLButtonElement | null} */ (
    $("review-card-host")?.querySelector(`[data-card-audio="${speed}"]`)
  );
  void playCardTts(card.id, speed, btn);
}
