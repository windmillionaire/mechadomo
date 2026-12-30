import { showToast, swapPanel } from "toolbox-ui";
import { apiJson } from "../api.js";
import {
  cancelRecording,
  evaluateAudioBlob,
  playCardAudio,
  renderFeedbackCard,
  toggleRecording,
} from "../audio.js";
import { $, computeDaysUntil, setCountBadge } from "../dom.js";
import { refreshOfflineBadge, reviewQueue } from "../offline.js";
import { actions, getDeckProfile, state } from "../state.js";

// ── TAB 1: REVIEW & DECK (Scoped Profile Deck Header, Study Queue, Cards) ────

export function renderDeckContextHeader() {
  const p = getDeckProfile();
  if (!p) return;

  $("deck-profile-name").textContent = p.name;
  $("profile-chip").textContent = `${String(p.target_lang || "es").toUpperCase()} · ${p.cefr_level || "A2"}`;

  const days = computeDaysUntil(p.goal_date);
  const cdChip = $("countdown-chip");
  if (days !== null && days >= 0) {
    cdChip.textContent = `${p.goal_title || "Goal"} · ${days}d`;
    cdChip.hidden = false;
    $("kpi-goal-label").textContent = p.goal_title || "Goal";
    $("kpi-goal-value").textContent = `${days}d`;
  } else {
    cdChip.hidden = true;
    $("kpi-goal-label").textContent = "Level";
    $("kpi-goal-value").textContent = p.cefr_level || "A2";
  }

  const dialectParts = [`Speak: ${p.spoken_dialect}`, `Listen: ${p.listening_dialect}`];
  if (p.secondary_lang) dialectParts.push(`Survival: ${String(p.secondary_lang).toUpperCase()}`);
  $("deck-profile-dialects").textContent = dialectParts.join(" · ");

  $("deck-export-csv-link").setAttribute("href", `/api/export?format=csv&profile_id=${encodeURIComponent(p.id)}`);

  const totalCards =
    state.reviewQueue?.profile?.id === p.id && typeof state.reviewQueue?.total_cards === "number"
      ? state.reviewQueue.total_cards
      : Number(p.card_count ?? 0);
  setCountBadge($("deck-cards-count-badge"), totalCards);

  const isCards = state.deckView === "cards";
  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#deck-view-toggle button[data-deck-view]")
  ).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.deckView === (isCards ? "cards" : "study")));
  });
  $("deck-study-pane").hidden = isCards;
  $("deck-cards-pane").hidden = !isCards;

  const chipsWrap = $("review-profile-chips-wrap");
  const chipsHost = $("review-profile-chips");
  if (state.profiles.length > 1) {
    chipsWrap.hidden = false;
    chipsHost.replaceChildren();
    for (const prof of state.profiles) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "tb-chip";
      chip.setAttribute("aria-pressed", String(prof.id === p.id));
      const label = document.createElement("span");
      label.textContent = prof.name;
      chip.append(label);
      const due = Number(prof.due_count ?? 0);
      if (due > 0) {
        const cnt = document.createElement("span");
        cnt.className = "tb-count";
        const inner = document.createElement("span");
        inner.textContent = String(due);
        cnt.append(inner);
        chip.append(cnt);
      }
      chip.addEventListener("click", () => {
        if (prof.id === p.id) return;
        actions.openProfileDeck?.(prof.id, { view: state.deckView });
      });
      chipsHost.append(chip);
    }
  } else {
    chipsWrap.hidden = true;
    chipsHost.replaceChildren();
  }
}

export function setDeckView(view, { updateHash = true } = {}) {
  cancelRecording();
  const next = view === "cards" ? "cards" : "study";
  state.deckView = next;
  const panel = $("panel-review");
  swapPanel(panel, () => {
    renderDeckContextHeader();
  });
  if (updateHash) {
    actions.syncUrlHash?.();
  }
  if (next === "cards") {
    actions.loadAllCards?.();
  } else if (state.reviewQueue?.profile?.id !== getDeckProfile()?.id) {
    loadReviewQueue();
  }
}

export async function loadReviewQueue({ profileId = "" } = {}) {
  cancelRecording();
  state.cardEvalSeq += 1;
  const pid = profileId || getDeckProfile()?.id || "";
  const params = new URLSearchParams();
  if (pid) params.set("profile_id", pid);
  if (state.reviewDeckFilter) params.set("deck", state.reviewDeckFilter);
  const qs = params.toString() ? `?${params.toString()}` : "";
  try {
    const data = await apiJson(`/api/review/queue${qs}`);
    if (pid && getDeckProfile()?.id !== pid) return;
    state.reviewQueue = data;
    state.reviewIndex = 0;
    state.cardRevealed = false;
    state.cardSpeakResult = null;
    state.cardShownAt = Date.now();
    if (data.profile?.id && !state.reviewDeckFilter) {
      const targetProf = state.profiles.find((x) => x.id === data.profile.id);
      if (targetProf) {
        targetProf.due_count = Number(data.due_total || 0);
        targetProf.card_count = Number(data.total_cards || 0);
      }
    }
    renderDeckContextHeader();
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
        const modeLabel = state.user?.accent_mode === "fast" ? "Fast" : "Detailed";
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
  modeChip.title = "Tap to toggle between Detailed 2-Pass and Fast (~1s)";
  const mcSpan = document.createElement("span");
  mcSpan.textContent = state.user?.accent_mode === "fast" ? "Fast" : "Detailed 2-Pass";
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
    state.reviewQueue.due_total = Math.max(0, (state.reviewQueue.due_total || 0) - 1);
    const prof = state.profiles.find((x) => x.id === state.reviewQueue?.profile?.id);
    if (prof && Number(prof.due_count || 0) > 0) {
      prof.due_count = Number(prof.due_count) - 1;
    }
  }
  renderDeckContextHeader();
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
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#deck-view-toggle button[data-deck-view]")
  )) {
    btn.addEventListener("click", () => setDeckView(btn.dataset.deckView || "study"));
  }
  $("deck-profiles-link").addEventListener("click", (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    actions.switchTab?.("profile");
  });
  $("review-empty-add-card-btn").addEventListener("click", () => actions.openCardDialog?.(null));
  $("review-empty-browse-cards-btn").addEventListener("click", () => setDeckView("cards"));
  $("review-practice-more-btn").addEventListener("click", () => {
    state.reviewDeckFilter = "";
    loadReviewQueue();
  });
}
