import { showToast, swapPanel } from "toolbox-ui";
import { apiJson } from "../api.js";
import {
  cancelRecording,
  evaluateAudioBlob,
  playCardAudio,
  renderFeedbackCard,
  toggleRecording,
} from "../audio.js";
import { $, setCountBadge } from "../dom.js";
import { refreshOfflineBadge, reviewQueue } from "../offline.js";
import { actions, state } from "../state.js";

// ── TAB 1: REVIEW (FSRS Daily Queue) ─────────────────────────────────────────

export async function loadReviewQueue() {
  cancelRecording();
  state.cardEvalSeq += 1;
  const qs = state.reviewDeckFilter ? `?deck=${encodeURIComponent(state.reviewDeckFilter)}` : "";
  try {
    const data = await apiJson(`/api/review/queue${qs}`);
    state.reviewQueue = data;
    state.reviewIndex = 0;
    state.cardRevealed = false;
    state.cardSpeakResult = null;
    state.cardShownAt = Date.now();
    renderReviewTab();
  } catch (err) {
    showToast(err.message || "Could not load review queue.", { tone: "danger" });
  }
}

export function renderReviewTab() {
  const q = state.reviewQueue;
  if (!q) return;

  $("kpi-due").textContent = String(q.due_total || 0);
  $("kpi-reviewed").textContent = String(q.reviewed_today || 0);
  $("kpi-streak").textContent = `${q.streak_days || 0}d`;

  const dueBadge = $("tab-due-badge");
  const rem = Math.max(0, (q.cards?.length || 0) - state.reviewIndex);
  setCountBadge(dueBadge, rem);
  dueBadge.hidden = rem === 0;

  // Deck filter chips (D5-A 6px .tb-chip)
  const chips = $("review-deck-chips");
  chips.replaceChildren();
  const makeChip = (label, val, count) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "tb-chip";
    b.setAttribute("aria-pressed", String(state.reviewDeckFilter === val));
    const span = document.createElement("span");
    span.textContent = label;
    b.append(span);
    if (count !== undefined) {
      const cnt = document.createElement("span");
      cnt.className = "tb-count";
      const inner = document.createElement("span");
      inner.textContent = String(count);
      cnt.append(inner);
      b.append(cnt);
    }
    b.addEventListener("click", () => {
      state.reviewDeckFilter = val;
      loadReviewQueue();
    });
    chips.append(b);
  };
  makeChip("All Decks", "", q.due_total);
  for (const d of q.decks || []) {
    makeChip(d.deck, d.deck, (d.due_review || 0) + (d.new_count || 0));
  }

  const host = $("review-card-host");
  const empty = $("review-empty");
  const cards = q.cards || [];
  if (state.reviewIndex >= cards.length) {
    host.replaceChildren();
    empty.hidden = false;
    return;
  }
  empty.hidden = true;
  const card = cards[state.reviewIndex];
  host.replaceChildren();

  const wrap = document.createElement("article");
  wrap.className = `flashcard-card${card.card_type === "sign" ? " is-sign" : ""}`;

  const top = document.createElement("div");
  top.className = "row-between";
  const leftBadges = document.createElement("div");
  leftBadges.className = "row-inline wrap";
  const typeBadge = document.createElement("span");
  typeBadge.className = card.card_type === "speak" ? "pill pill-accent" : "badge";
  typeBadge.textContent = card.card_type.charAt(0).toUpperCase() + card.card_type.slice(1);
  const deckBadge = document.createElement("span");
  deckBadge.className = "badge";
  deckBadge.textContent = card.deck;
  const voiceBadge = document.createElement("span");
  voiceBadge.className = "muted tiny";
  voiceBadge.textContent = `${card.voice_dialect || ""} · Card ${state.reviewIndex + 1} of ${cards.length}`;
  leftBadges.append(typeBadge, deckBadge, voiceBadge);
  top.append(leftBadges);
  wrap.append(top);

  const front = document.createElement("div");
  front.className = "flashcard-front";
  if (card.card_type === "sign") {
    const signBox = document.createElement("span");
    signBox.className = "sign-banner";
    signBox.textContent = card.front;
    front.append(signBox);
  } else {
    front.textContent = card.front;
  }
  wrap.append(front);

  const audioBar = document.createElement("div");
  audioBar.className = "flashcard-audio-bar";

  const playNormal = document.createElement("button");
  playNormal.type = "button";
  playNormal.className = "btn btn-secondary btn-sm";
  const pnSpan = document.createElement("span");
  pnSpan.textContent = "Listen";
  playNormal.append(pnSpan);
  playNormal.addEventListener("click", () => playCardAudio(card.id, "normal", playNormal));

  const playSlow = document.createElement("button");
  playSlow.type = "button";
  playSlow.className = "btn btn-secondary btn-sm";
  const psSpan = document.createElement("span");
  psSpan.textContent = "Slow";
  playSlow.append(psSpan);
  playSlow.addEventListener("click", () => playCardAudio(card.id, "slow", playSlow));

  const speakBtn = document.createElement("button");
  speakBtn.type = "button";
  speakBtn.className = "btn btn-secondary btn-sm record-btn";
  const dot = document.createElement("span");
  dot.className = "rec-dot";
  const spLabel = document.createElement("span");
  spLabel.textContent = "Check My Accent";
  speakBtn.append(dot, spLabel);

  const inlineFb = document.createElement("div");
  inlineFb.hidden = true;

  speakBtn.addEventListener("click", () => {
    const targetCardId = card.id;
    toggleRecording({
      key: `review:${targetCardId}`,
      onStart: () => {
        state.cardEvalSeq += 1;
        state.cardSpeakResult = null;
        inlineFb.hidden = true;
        inlineFb.replaceChildren();
        speakBtn.classList.add("recording");
        spLabel.textContent = "Stop & Grade (0s)";
      },
      onTick: (sec) => {
        spLabel.textContent = `Stop & Grade (${sec}s)`;
      },
      onCancel: () => {
        speakBtn.classList.remove("recording");
        speakBtn.disabled = false;
        spLabel.textContent = "Check My Accent";
      },
      onError: (msg) => {
        speakBtn.classList.remove("recording");
        spLabel.textContent = "Check My Accent";
        showToast(msg, { tone: "danger" });
      },
      onStop: async ({ blob, mimeType, durationSec }) => {
        const mySeq = ++state.cardEvalSeq;
        speakBtn.classList.remove("recording");
        speakBtn.disabled = true;
        const evalStart = Date.now();
        const modeLabel = state.user?.accent_mode === "fast" ? "Fast Helium" : "Neon";
        spLabel.textContent = `Grading (${modeLabel})...`;
        const gradeTimer = window.setInterval(() => {
          const s = Math.max(1, Math.floor((Date.now() - evalStart) / 1000));
          spLabel.textContent = `Grading (${s}s)...`;
        }, 500);
        try {
          const targetPhrase =
            card.card_type === "listen" || card.card_type === "sign" ? card.example || card.front : card.back;
          const res = await evaluateAudioBlob({
            blob,
            mimeType,
            durationSec,
            promptText: card.front,
            targetText: targetPhrase,
            cardId: targetCardId,
          });
          const activeCard = state.reviewQueue?.cards?.[state.reviewIndex];
          if (mySeq !== state.cardEvalSeq || activeCard?.id !== targetCardId) {
            return;
          }
          state.cardSpeakResult = res;
          renderFeedbackCard(inlineFb, res, {
            targetText: card.back,
            voiceDialect: card.voice_dialect,
          });
          revealCurrentCardAnswer({ suggestedGrade: res?.suggested_fsrs_grade || 0 });
        } catch (err) {
          if (mySeq === state.cardEvalSeq) showToast(err.message, { tone: "danger" });
        } finally {
          window.clearInterval(gradeTimer);
          speakBtn.disabled = false;
          spLabel.textContent = "Check My Accent";
        }
      },
    });
  });

  const modeChip = document.createElement("button");
  modeChip.type = "button";
  modeChip.className = "tb-chip";
  modeChip.setAttribute("aria-pressed", String(state.user?.accent_mode !== "fast"));
  modeChip.title = "Tap to toggle between Neon 2-Pass and Fast Helium (~1s)";
  const mcSpan = document.createElement("span");
  mcSpan.textContent = state.user?.accent_mode === "fast" ? "Fast Helium" : "Neon 2-Pass";
  modeChip.append(mcSpan);
  modeChip.addEventListener("click", () => actions.toggleAccentMode?.());

  audioBar.append(playNormal, playSlow, speakBtn, modeChip);
  wrap.append(audioBar);

  if (state.cardSpeakResult && state.cardSpeakResult.attempt?.card_id === card.id) {
    renderFeedbackCard(inlineFb, state.cardSpeakResult, {
      targetText: card.back,
      voiceDialect: card.voice_dialect,
    });
  }
  wrap.append(inlineFb);

  const revBtn = document.createElement("button");
  revBtn.type = "button";
  revBtn.id = "reveal-card-btn";
  revBtn.className = "btn btn-primary full-width";
  revBtn.hidden = state.cardRevealed;
  const rSpan = document.createElement("span");
  rSpan.textContent = "Show Answer (Space)";
  revBtn.append(rSpan);
  revBtn.addEventListener("click", () => {
    revealCurrentCardAnswer();
  });
  wrap.append(revBtn);

  const ans = document.createElement("div");
  ans.className = "flashcard-answer tb-panel-swap";
  ans.hidden = !state.cardRevealed;

  const back = document.createElement("div");
  back.className = "flashcard-back-text";
  back.textContent = card.back;
  ans.append(back);

  if (card.example) {
    const ex = document.createElement("div");
    ex.className = "flashcard-example";
    ex.textContent = card.example;
    ans.append(ex);
  }
  if (card.notes) {
    const nt = document.createElement("div");
    nt.className = "flashcard-notes";
    nt.textContent = card.notes;
    ans.append(nt);
  }

  const previews = card.interval_previews || { 1: "10m", 2: "12h", 3: "1d", 4: "4d" };
  const suggested = state.cardSpeakResult?.suggested_fsrs_grade || 0;
  const grid = document.createElement("div");
  grid.className = "fsrs-grade-grid";
  /** @type {Array<[number, string]>} */
  const labels = [
    [1, "Again"],
    [2, "Hard"],
    [3, "Good"],
    [4, "Easy"],
  ];
  for (const [g, text] of labels) {
    const gb = document.createElement("button");
    gb.type = "button";
    gb.className = `grade-btn${suggested === g ? " suggested" : ""}`;
    gb.dataset.grade = String(g);
    const st = document.createElement("strong");
    st.textContent = text;
    const iv = document.createElement("span");
    iv.textContent = previews[String(g)] || "";
    gb.append(st, iv);
    gb.addEventListener("click", () => submitReviewGrade(card, g));
    grid.append(gb);
  }
  ans.append(grid);
  wrap.append(ans);

  host.append(wrap);
}

export function revealCurrentCardAnswer({ suggestedGrade = null } = {}) {
  const host = $("review-card-host");
  const wrap = host?.querySelector(".flashcard-card");
  const revBtn = wrap?.querySelector("#reveal-card-btn");
  const ans = wrap?.querySelector(".flashcard-answer");
  if (!wrap || !ans) {
    state.cardRevealed = true;
    renderReviewTab();
    return;
  }

  const hadFocusOnReveal = revBtn && document.activeElement === revBtn;
  state.cardRevealed = true;

  if (suggestedGrade !== null) {
    const gradeVal = Number(suggestedGrade) || 0;
    for (const btn of ans.querySelectorAll(".grade-btn")) {
      btn.classList.toggle("suggested", Number(btn.dataset.grade) === gradeVal);
    }
  }

  if (ans.hidden) {
    swapPanel(
      wrap,
      () => {
        if (revBtn) revBtn.hidden = true;
        ans.hidden = false;
      },
      { revealSelector: ".flashcard-answer" },
    );
  } else if (revBtn) {
    revBtn.hidden = true;
  }

  if (hadFocusOnReveal) {
    const nextBtn = ans.querySelector(".grade-btn.suggested") || ans.querySelector('.grade-btn[data-grade="3"]');
    nextBtn?.focus?.({ preventScroll: true });
  }
}

export async function submitReviewGrade(card, grade) {
  cancelRecording();
  state.cardEvalSeq += 1;
  const elapsedMs = Math.max(0, Date.now() - state.cardShownAt);
  const owner = state.user?.id || "";
  const clientReviewId = `rev_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  const payload = {
    card_id: card.id,
    grade,
    elapsed_ms: elapsedMs,
    speaking_attempt_id:
      state.cardSpeakResult?.attempt?.card_id === card.id ? state.cardSpeakResult?.attempt?.id || "" : "",
    client_review_id: clientReviewId,
    reviewed_at: new Date().toISOString(),
  };

  state.reviewIndex += 1;
  state.cardRevealed = false;
  state.cardSpeakResult = null;
  state.cardShownAt = Date.now();
  if (state.reviewQueue) {
    state.reviewQueue.reviewed_today = (state.reviewQueue.reviewed_today || 0) + 1;
  }
  renderReviewTab();

  try {
    await apiJson("/api/review/grade", {
      method: "POST",
      headers: { "X-Toolbox-Queue-Owner": owner },
      body: JSON.stringify(payload),
    });
  } catch {
    await reviewQueue.enqueue("review_grade", payload, clientReviewId, owner);
    await refreshOfflineBadge();
    showToast("Saved review offline — will sync automatically.", { tone: "warm" });
  }
}

export function wireReviewEvents() {
  $("review-practice-more-btn").addEventListener("click", () => {
    state.reviewDeckFilter = "";
    loadReviewQueue();
  });
}
