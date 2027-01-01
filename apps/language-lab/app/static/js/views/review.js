import { createQueryEpoch, showToast, showUndoToast, swapPanel, tbIcon } from "toolbox-ui";
import { apiJson } from "../api.js";
import {
  cancelRecording,
  evaluateAudioBlob,
  playCardAudio,
  renderFeedbackCard,
  stopActiveAudio,
  toggleRecording,
} from "../audio.js";
import { $, computeDaysUntil, formatDuration, setCountBadge } from "../dom.js";
import { refreshOfflineBadge, reviewQueue } from "../offline.js";
import { actions, getDeckProfile, state } from "../state.js";

// ── TAB 1: REVIEW & DECK (Scoped Profile Deck Header, Study Queue, Cards) ────

const reviewQueueEpoch = createQueryEpoch();

const GRADE_NAMES = { 1: "Again", 2: "Hard", 3: "Good", 4: "Easy" };

/**
 * Split a `listen` card front into a spoiler-free cue and a masked target-language script.
 * @param {string} rawFront
 * @returns {{ cue: string, script: string }}
 */
export function parseListenFront(rawFront) {
  const text = String(rawFront || "").trim();
  const m = text.match(/«([^»]+)»/);
  if (m) {
    const script = `«${m[1].trim()}»`;
    const before = text.slice(0, m.index).trim();
    const after = text.slice((m.index || 0) + m[0].length).trim();
    const cue = [before, after].filter(Boolean).join(" ").trim() || "Listen to the native clip:";
    return { cue, script };
  }
  return {
    cue: "Listen to the native audio:",
    script: text,
  };
}

/**
 * Parse a `cloze` card front (`___`) and extract its fill token and optional trailing hint.
 * @param {string} rawFront
 * @param {string} rawBack
 * @returns {{ before: string, after: string, hasBlank: boolean, fillText: string, hint: string }}
 */
export function parseClozeFront(rawFront, rawBack) {
  let text = String(rawFront || "").trim();
  let hint = "";
  const hintMatch = text.match(/\s*\(([^()]{4,140})\)\s*$/);
  if (hintMatch) {
    hint = hintMatch[1].trim();
    text = text.slice(0, hintMatch.index).trim();
  }
  text = text.replace(/^Complete:\s*/i, "").trim();

  const blankMatch = text.match(/_{2,}/);
  const backStr = String(rawBack || "").trim();
  const fillText = backStr.split(/\s+[—–-]\s+|\s*:\s*/)[0].trim() || backStr || "___";
  if (!blankMatch) {
    return { before: text, after: "", hasBlank: false, fillText, hint };
  }
  const idx = blankMatch.index || 0;
  return {
    before: text.slice(0, idx),
    after: text.slice(idx + blankMatch[0].length),
    hasBlank: true,
    fillText,
    hint,
  };
}

function makeKbdHint(label) {
  const kbd = document.createElement("kbd");
  kbd.className = "tb-kbd-hint";
  kbd.textContent = label;
  return kbd;
}

export function clearLastReviewUndo() {
  state.lastReviewUndo = null;
  if (state.lastReviewUndoToast) {
    const toast = state.lastReviewUndoToast;
    state.lastReviewUndoToast = null;
    toast.dismiss?.();
  }
  const btn = $("review-undo-btn");
  if (btn) btn.hidden = true;
}

function syncUndoButton() {
  const btn = $("review-undo-btn");
  if (!btn) return;
  btn.hidden = !state.lastReviewUndo;
}

export function renderDeckContextHeader() {
  const p = getDeckProfile();
  if (!p) return;

  $("deck-profile-name").textContent = p.name;
  const langLevel = `${String(p.target_lang || "es").toUpperCase()} · ${p.cefr_level || "A2"}`;
  $("profile-chip").textContent = langLevel;

  const pickerLabel = $("deck-picker-label");
  if (pickerLabel) {
    const shortName = String(p.name || "").split(/\s*[—–-]\s*/)[0].trim() || p.name;
    pickerLabel.textContent = `${shortName} · ${p.cefr_level || "A2"}`;
  }

  const isCards = state.deckView === "cards";
  const days = computeDaysUntil(p.goal_date);
  const cdChip = $("countdown-chip");
  if (days !== null && days >= 0) {
    cdChip.textContent = `${p.goal_title || "Goal"} · ${days}d`;
    cdChip.hidden = !isCards;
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

  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#deck-view-toggle button[data-deck-view]")
  ).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.deckView === (isCards ? "cards" : "study")));
  });
  $("deck-study-pane").hidden = isCards;
  $("deck-cards-pane").hidden = !isCards;

  const pickerList = $("deck-picker-list");
  if (pickerList) {
    pickerList.replaceChildren();
    for (const prof of state.profiles) {
      const item = document.createElement("button");
      item.type = "button";
      item.className = `list-item-card interactive deck-picker-item${prof.id === p.id ? " active" : ""}`;
      item.setAttribute("aria-pressed", String(prof.id === p.id));

      const topRow = document.createElement("div");
      topRow.className = "row-between";
      const nameEl = document.createElement("strong");
      nameEl.textContent = prof.name;
      const rightBadges = document.createElement("div");
      rightBadges.className = "row-inline";
      const lvl = document.createElement("span");
      lvl.className = "badge badge-quiet";
      lvl.textContent = `${String(prof.target_lang || "es").toUpperCase()} · ${prof.cefr_level || "A2"}`;
      rightBadges.append(lvl);
      const due = Number(prof.due_count ?? 0);
      if (due > 0) {
        const cnt = document.createElement("span");
        cnt.className = "tb-count tb-count-accent";
        const inner = document.createElement("span");
        inner.textContent = String(due);
        cnt.append(inner);
        rightBadges.append(cnt);
      }
      topRow.append(nameEl, rightBadges);

      const subRow = document.createElement("div");
      subRow.className = "muted tiny";
      subRow.textContent = `Speak: ${prof.spoken_dialect} · Listen: ${prof.listening_dialect}`;

      item.append(topRow, subRow);
      item.addEventListener("click", () => {
        actions.closeDialogById?.("deck-picker-dialog");
        if (prof.id === p.id) return;
        actions.openProfileDeck?.(prof.id, { view: state.deckView });
      });
      pickerList.append(item);
    }
  }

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
  stopActiveAudio();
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
  stopActiveAudio();
  clearLastReviewUndo();
  state.cardEvalSeq += 1;
  const token = reviewQueueEpoch.next();
  const pid = profileId || getDeckProfile()?.id || "";
  const params = new URLSearchParams();
  if (pid) params.set("profile_id", pid);
  if (state.reviewDeckFilter) params.set("deck", state.reviewDeckFilter);
  const qs = params.toString() ? `?${params.toString()}` : "";
  try {
    const data = await apiJson(`/api/review/queue${qs}`, { signal: token.signal });
    if (!token.isCurrent()) return;
    if (pid && getDeckProfile()?.id !== pid) return;
    state.reviewQueue = data;
    state.reviewIndex = 0;
    state.cardRevealed = false;
    state.listenTranscriptPeeked = false;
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
    if (err?.name === "AbortError" || !token.isCurrent()) return;
    showToast(err.message || "Could not load review queue.", { tone: "danger" });
  }
}

export function playCurrentReviewCardAudio(speed = "normal") {
  const host = $("review-card-host");
  const target = /** @type {HTMLButtonElement | null} */ (
    host?.querySelector(speed === "slow" ? "[data-card-audio='slow']" : "[data-card-audio='normal']")
  );
  if (target) {
    target.click();
    return;
  }
  const card = state.reviewQueue?.cards?.[state.reviewIndex];
  if (card) {
    void playCardAudio(card.id, speed);
  }
}

export function renderReviewTab() {
  const q = state.reviewQueue;
  if (!q) return;

  $("kpi-due").textContent = String(q.due_total || 0);
  $("kpi-reviewed").textContent = String(q.reviewed_today || 0);
  $("kpi-streak").textContent = `${q.streak_days || 0}d`;
  syncUndoButton();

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

  // Card header: type, deck, dialect, and dormant YouTube Source Clip provenance chip
  const top = document.createElement("div");
  top.className = "row-between";
  const leftBadges = document.createElement("div");
  leftBadges.className = "row-inline wrap";
  const typeBadge = document.createElement("span");
  typeBadge.className = card.card_type === "speak" || card.card_type === "listen" ? "pill pill-accent" : "badge";
  typeBadge.textContent = card.card_type.charAt(0).toUpperCase() + card.card_type.slice(1);
  const deckBadge = document.createElement("span");
  deckBadge.className = "badge";
  deckBadge.textContent = card.deck;
  const voiceBadge = document.createElement("span");
  voiceBadge.className = "muted tiny num";
  voiceBadge.textContent = `${card.voice_dialect || ""} · Card ${state.reviewIndex + 1} of ${cards.length}`;
  leftBadges.append(typeBadge, deckBadge, voiceBadge);
  top.append(leftBadges);

  if (card.video_id) {
    const startSec = Number(card.clip_start_sec || 0);
    const endSec = Number(card.clip_end_sec || 0);
    const rangeTxt =
      endSec > startSec
        ? ` · ${formatDuration(startSec) || "0:00"}–${formatDuration(endSec)}`
        : startSec > 0
          ? ` · ${formatDuration(startSec)}`
          : "";
    const clipBtn = document.createElement("button");
    clipBtn.type = "button";
    clipBtn.className = "source-clip-btn";
    clipBtn.title = card.video_title
      ? `Open “${card.video_title}” in Watch and loop this clip`
      : "Open source video in Watch and loop this clip";
    const clipSpan = document.createElement("span");
    clipSpan.textContent = `Source clip${rangeTxt}`;
    clipBtn.append(tbIcon("external", "sm"), clipSpan);
    clipBtn.addEventListener("click", () => {
      stopActiveAudio();
      actions.jumpToSourceClip?.(card);
    });
    top.append(clipBtn);
  }
  wrap.append(top);

  // Card Front (Audio-First Listen Stage | Styled Cloze Slot | Sign Banner | Standard Prompt)
  const isListen = card.card_type === "listen";
  /** @type {HTMLElement | null} */
  let listenFill = null;
  /** @type {HTMLElement | null} */
  let listenStatus = null;

  if (isListen) {
    const parsed = parseListenFront(card.front);
    const stage = document.createElement("div");
    stage.className = "blind-listen-stage";

    const stageHead = document.createElement("div");
    stageHead.className = "row-between";
    const cueLbl = document.createElement("span");
    cueLbl.className = "blind-cue-label";
    cueLbl.textContent = parsed.cue;
    listenStatus = document.createElement("span");
    listenStatus.className = "muted tiny num";
    listenStatus.textContent = "Audio-first";
    stageHead.append(cueLbl, listenStatus);

    const waveBar = document.createElement("div");
    waveBar.className = "audio-wave-bar";

    const playNormal = document.createElement("button");
    playNormal.type = "button";
    playNormal.className = "btn btn-primary btn-sm";
    playNormal.dataset.cardAudio = "normal";
    const pnSpan = document.createElement("span");
    pnSpan.textContent = "Listen";
    playNormal.append(pnSpan, makeKbdHint("R"));

    const playSlow = document.createElement("button");
    playSlow.type = "button";
    playSlow.className = "btn btn-secondary btn-sm";
    playSlow.dataset.cardAudio = "slow";
    const psSpan = document.createElement("span");
    psSpan.textContent = "Slow";
    playSlow.append(psSpan, makeKbdHint("S"));

    const prog = document.createElement("div");
    prog.className = "tb-progress";
    prog.setAttribute("aria-hidden", "true");
    listenFill = document.createElement("span");
    listenFill.className = "tb-progress-fill";
    prog.append(listenFill);

    const wireListenPlay = (btn, speed) => {
      btn.addEventListener("click", () => {
        void playCardAudio(card.id, speed, btn, {
          onProgress: (ratio) => listenFill?.style.setProperty("--progress", String(ratio)),
          onStatus: (txt) => {
            if (listenStatus) listenStatus.textContent = txt;
          },
          onEnd: () => {
            listenFill?.style.setProperty("--progress", "0");
            if (listenStatus) listenStatus.textContent = "Ready";
          },
        });
      });
    };
    wireListenPlay(playNormal, "normal");
    wireListenPlay(playSlow, "slow");

    waveBar.append(playNormal, playSlow, prog);

    const maskRow = document.createElement("div");
    maskRow.className = "transcript-mask";
    maskRow.dataset.listenScript = parsed.script;

    const scriptVisible = state.listenTranscriptPeeked || state.cardRevealed;
    const maskText = document.createElement("span");
    maskText.className = scriptVisible ? "transcript-revealed" : "transcript-hidden-note";
    maskText.dataset.listenMaskText = "true";
    maskText.textContent = scriptVisible
      ? parsed.script
      : "Transcript hidden until reveal — listen first";
    maskRow.append(maskText);

    if (!state.cardRevealed) {
      const peekBtn = document.createElement("button");
      peekBtn.type = "button";
      peekBtn.className = "tb-chip";
      peekBtn.dataset.listenPeekBtn = "true";
      peekBtn.setAttribute("aria-pressed", String(state.listenTranscriptPeeked));
      const pkSpan = document.createElement("span");
      pkSpan.textContent = state.listenTranscriptPeeked ? "Hide script" : "Peek transcript";
      peekBtn.append(pkSpan);
      peekBtn.addEventListener("click", () => {
        state.listenTranscriptPeeked = !state.listenTranscriptPeeked;
        const show = state.listenTranscriptPeeked || state.cardRevealed;
        maskText.className = show ? "transcript-revealed" : "transcript-hidden-note";
        maskText.textContent = show ? parsed.script : "Transcript hidden until reveal — listen first";
        peekBtn.setAttribute("aria-pressed", String(state.listenTranscriptPeeked));
        pkSpan.textContent = state.listenTranscriptPeeked ? "Hide script" : "Peek transcript";
      });
      maskRow.append(peekBtn);
    }

    stage.append(stageHead, waveBar, maskRow);
    wrap.append(stage);
  } else if (card.card_type === "cloze") {
    const parsed = parseClozeFront(card.front, card.back);
    const front = document.createElement("div");
    front.className = "flashcard-front";
    if (parsed.hasBlank) {
      if (parsed.before) front.append(document.createTextNode(parsed.before));
      const slot = document.createElement("span");
      slot.className = state.cardRevealed ? "cloze-slot filled" : "cloze-slot";
      slot.dataset.clozeFill = parsed.fillText;
      slot.textContent = state.cardRevealed ? parsed.fillText : "___";
      front.append(slot);
      if (parsed.after) front.append(document.createTextNode(parsed.after));
    } else {
      front.textContent = card.front;
    }
    wrap.append(front);
    if (parsed.hint) {
      const hintEl = document.createElement("div");
      hintEl.className = "muted tiny cloze-hint";
      hintEl.textContent = parsed.hint;
      wrap.append(hintEl);
    }
  } else if (card.card_type === "sign") {
    const front = document.createElement("div");
    front.className = "flashcard-front";
    const signBox = document.createElement("span");
    signBox.className = "sign-banner";
    signBox.textContent = card.front;
    front.append(signBox);
    wrap.append(front);
  } else {
    const front = document.createElement("div");
    front.className = "flashcard-front";
    front.textContent = card.front;
    wrap.append(front);
  }

  // Audio & Accent Action Bar
  const audioBar = document.createElement("div");
  audioBar.className = "flashcard-audio-bar";

  if (!isListen) {
    const playNormal = document.createElement("button");
    playNormal.type = "button";
    playNormal.className = "btn btn-secondary btn-sm";
    playNormal.dataset.cardAudio = "normal";
    const pnSpan = document.createElement("span");
    pnSpan.textContent = "Listen";
    playNormal.append(pnSpan, makeKbdHint("R"));
    playNormal.addEventListener("click", () => playCardAudio(card.id, "normal", playNormal));

    const playSlow = document.createElement("button");
    playSlow.type = "button";
    playSlow.className = "btn btn-secondary btn-sm";
    playSlow.dataset.cardAudio = "slow";
    const psSpan = document.createElement("span");
    psSpan.textContent = "Slow";
    playSlow.append(psSpan, makeKbdHint("S"));
    playSlow.addEventListener("click", () => playCardAudio(card.id, "slow", playSlow));

    audioBar.append(playNormal, playSlow);
  }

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
            profileId: card.profile_id || getDeckProfile()?.id || "",
          });
          const activeCard = state.reviewQueue?.cards?.[state.reviewIndex];
          if (mySeq !== state.cardEvalSeq || activeCard?.id !== targetCardId) {
            return;
          }
          state.cardSpeakResult = res;
          renderFeedbackCard(inlineFb, res, {
            targetText: targetPhrase,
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
  modeChip.className = "tb-chip flashcard-mode-chip";
  modeChip.setAttribute("aria-pressed", String(state.user?.accent_mode !== "fast"));
  modeChip.title = "Tap to toggle between Detailed 2-Pass and Fast (~1s)";
  const mcSpan = document.createElement("span");
  mcSpan.textContent = state.user?.accent_mode === "fast" ? "Fast" : "Detailed 2-Pass";
  modeChip.append(mcSpan);
  modeChip.addEventListener("click", () => actions.toggleAccentMode?.());

  audioBar.append(speakBtn, modeChip);
  wrap.append(audioBar);

  if (state.cardSpeakResult && state.cardSpeakResult.attempt?.card_id === card.id) {
    const targetPhrase =
      card.card_type === "listen" || card.card_type === "sign" ? card.example || card.front : card.back;
    renderFeedbackCard(inlineFb, state.cardSpeakResult, {
      targetText: targetPhrase,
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
  rSpan.textContent = "Show Answer";
  revBtn.append(rSpan, makeKbdHint("Space"));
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
  grid.setAttribute("role", "group");
  grid.setAttribute("aria-label", "Rate recall");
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

  // Unmask listen transcript & fill cloze slots in place without losing DOM focus
  const maskRow = /** @type {HTMLElement | null} */ (wrap.querySelector(".transcript-mask"));
  if (maskRow) {
    const script = maskRow.dataset.listenScript || "";
    const maskText = maskRow.querySelector("[data-listen-mask-text]");
    if (maskText && script) {
      maskText.className = "transcript-revealed";
      maskText.textContent = script;
    }
    const peekBtn = /** @type {HTMLElement | null} */ (maskRow.querySelector("[data-listen-peek-btn]"));
    if (peekBtn) peekBtn.hidden = true;
  }
  for (const slot of /** @type {NodeListOf<HTMLElement>} */ (wrap.querySelectorAll(".cloze-slot"))) {
    slot.classList.add("filled");
    if (slot.dataset.clozeFill) slot.textContent = slot.dataset.clozeFill;
  }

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
  stopActiveAudio();
  state.cardEvalSeq += 1;

  if (state.lastReviewUndoToast) {
    const prevToast = state.lastReviewUndoToast;
    state.lastReviewUndoToast = null;
    prevToast.dismiss?.();
  }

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

  const prevIndex = state.reviewIndex;
  const prevReviewedToday = Number(state.reviewQueue?.reviewed_today || 0);
  const prevDueTotal = Number(state.reviewQueue?.due_total || 0);
  const prof = state.profiles.find((x) => x.id === state.reviewQueue?.profile?.id);
  const prevProfDue = prof ? Number(prof.due_count || 0) : 0;
  const intervalLabel = card.interval_previews?.[String(grade)] || "";

  const undoRec = {
    card: { ...card },
    prevIndex,
    prevReviewedToday,
    prevDueTotal,
    prevProfDue,
    grade,
    intervalLabel,
    clientReviewId,
    reviewLogId: "",
    queuedOffline: false,
    gradeFailed: false,
    owner,
    inFlight: null,
    cancelled: false,
    undoing: false,
  };
  state.lastReviewUndo = undoRec;

  state.reviewIndex += 1;
  state.cardRevealed = false;
  state.listenTranscriptPeeked = false;
  state.cardSpeakResult = null;
  state.cardShownAt = Date.now();
  if (state.reviewQueue) {
    state.reviewQueue.reviewed_today = prevReviewedToday + 1;
    state.reviewQueue.due_total = Math.max(0, prevDueTotal - 1);
    if (prof && prevProfDue > 0) {
      prof.due_count = prevProfDue - 1;
    }
  }
  renderDeckContextHeader();
  renderReviewTab();

  const gradeName = GRADE_NAMES[grade] || "Graded";
  const toastMsg = intervalLabel ? `Rated ${gradeName} (${intervalLabel})` : `Rated ${gradeName}`;
  state.lastReviewUndoToast = showUndoToast(toastMsg, {
    durationMs: 6000,
    tone: "ok",
    undoLabel: "Undo",
    onUndo: () => {
      void undoLastReviewGrade();
    },
  });

  undoRec.inFlight = (async () => {
    try {
      const res = await apiJson("/api/review/grade", {
        method: "POST",
        headers: { "X-Toolbox-Queue-Owner": owner },
        body: JSON.stringify(payload),
      });
      undoRec.reviewLogId = String(res.review_log_id || "");
    } catch {
      undoRec.gradeFailed = true;
      if (undoRec.cancelled) return;
      await reviewQueue.enqueue("review_grade", payload, clientReviewId, owner);
      undoRec.queuedOffline = true;
      await refreshOfflineBadge();
      if (state.lastReviewUndo === undoRec && !undoRec.cancelled) {
        state.lastReviewUndoToast?.dismiss?.();
        state.lastReviewUndoToast = showUndoToast("Saved review offline — will sync automatically.", {
          durationMs: 6000,
          tone: "warm",
          undoLabel: "Undo",
          onUndo: () => {
            void undoLastReviewGrade();
          },
        });
      }
    }
  })();

  await undoRec.inFlight;
}

export async function undoLastReviewGrade() {
  const rec = state.lastReviewUndo;
  if (!rec || rec.undoing) return;
  rec.undoing = true;
  rec.cancelled = true;
  cancelRecording();
  stopActiveAudio();

  if (state.lastReviewUndoToast) {
    const t = state.lastReviewUndoToast;
    state.lastReviewUndoToast = null;
    t.dismiss?.();
  }

  const undoBtn = $("review-undo-btn");
  if (undoBtn) undoBtn.disabled = true;

  try {
    if (rec.inFlight) {
      await rec.inFlight.catch(() => undefined);
    }

    // 1. Check offline IndexedDB reviewQueue first (offline undo requires zero network roundtrip)
    const pending = await reviewQueue.list();
    const isQueuedOffline = pending.some(
      (item) => item.client_id === rec.clientReviewId || item.payload?.client_review_id === rec.clientReviewId,
    );

    let restoredCard = rec.card;
    if (isQueuedOffline) {
      await reviewQueue.remove([rec.clientReviewId], rec.owner);
      await refreshOfflineBadge();
    } else if (rec.gradeFailed && !rec.queuedOffline && !rec.reviewLogId) {
      // Grade failed and was cancelled before offline enqueue — nothing to undo on server
      restoredCard = rec.card;
    } else if (rec.reviewLogId || rec.clientReviewId) {
      // 2. Server-side atomic FSRS snapshot restore (covers online grades & offline grades that already synced)
      const res = await apiJson("/api/review/undo", {
        method: "POST",
        body: JSON.stringify({
          review_log_id: rec.reviewLogId,
          client_review_id: rec.clientReviewId,
          card_id: rec.card.id,
        }),
      });
      if (res.card) restoredCard = res.card;
    }

    if (state.reviewQueue && Array.isArray(state.reviewQueue.cards)) {
      state.reviewQueue.cards[rec.prevIndex] = restoredCard;
      state.reviewQueue.reviewed_today = rec.prevReviewedToday;
      state.reviewQueue.due_total = rec.prevDueTotal;
    }
    const prof = state.profiles.find((x) => x.id === state.reviewQueue?.profile?.id);
    if (prof) {
      prof.due_count = rec.prevProfDue;
    }

    state.reviewIndex = rec.prevIndex;
    state.cardRevealed = true;
    state.listenTranscriptPeeked = false;
    state.cardSpeakResult = null;
    state.cardShownAt = Date.now();
    state.lastReviewUndo = null;

    renderDeckContextHeader();
    renderReviewTab();
    showToast("Undid last grade — card restored.", { tone: "accent" });
  } catch (err) {
    rec.undoing = false;
    rec.cancelled = false;
    showToast(err.message || "Could not undo last grade.", { tone: "danger" });
  } finally {
    if (undoBtn) undoBtn.disabled = false;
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
  $("deck-picker-btn")?.addEventListener("click", () => {
    actions.openDialogById?.("deck-picker-dialog");
  });
  $("deck-picker-manage-btn")?.addEventListener("click", () => {
    actions.closeDialogById?.("deck-picker-dialog");
    actions.switchTab?.("profile");
  });
  $("review-undo-btn").addEventListener("click", () => {
    void undoLastReviewGrade();
  });
  $("review-empty-add-card-btn").addEventListener("click", () => actions.openCardDialog?.(null));
  $("review-empty-browse-cards-btn").addEventListener("click", () => setDeckView("cards"));
  $("review-practice-more-btn").addEventListener("click", () => {
    state.reviewDeckFilter = "";
    loadReviewQueue();
  });
}
