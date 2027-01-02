/* Learn — End-of-Lesson Quick Quiz & Batch Card Generator (backed by Memory) */

import {
  disableAutofill,
  fetchMemoryDecks,
  focusIfFinePointer,
  openRememberDialog,
  scrollIntoViewSafe,
  showToast,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import {
  els,
  makeCheckSvg,
  makeUiIcon,
  renderFinishButton,
  renderInlineMarkdown,
  renderMarkdown,
  setLabelWithRobotIcon,
} from "../dom.js";
import { scheduleScrollJumpSync, updateDueBadges } from "../nav.js";
import { appHooks, state } from "../state.js";
import { syncLessonActionTilesExpanded } from "./recommendations.js";

const NEW_DECK_SENTINEL = "__tb_new_deck__";

export function buildCardPreviewSurface(draft) {
  const surface = document.createElement("div");
  surface.className = "card-preview-surface";

  const frontEl = document.createElement("div");
  frontEl.className = "card-preview-front";
  renderInlineMarkdown(frontEl, draft.front || "");
  surface.append(frontEl);

  const backEl = document.createElement("div");
  backEl.className = "card-preview-back";
  renderMarkdown(backEl, draft.back || "");
  surface.append(backEl);

  if (draft.hint) {
    const hintEl = document.createElement("div");
    hintEl.className = "card-preview-hint";
    const prefix = document.createElement("strong");
    prefix.textContent = "Hint: ";
    const hText = document.createElement("span");
    renderInlineMarkdown(hText, draft.hint);
    hintEl.append(prefix, hText);
    surface.append(hintEl);
  }
  return surface;
}

export function renderQuizPanel(quiz, { expandCompleted = false, expandActive = true } = {}) {
  els.lessonQuizPanel.hidden = false;
  els.lessonQuizPanel.replaceChildren();
  const lsn = state.activeLesson;
  const isCompleted = quiz.status === "completed";

  const details = document.createElement("details");
  details.className = isCompleted ? "quiz-results-details" : "quiz-results-details is-active";
  details.open = isCompleted ? Boolean(expandCompleted) : Boolean(expandActive);

  const summary = document.createElement("summary");
  summary.className = "quiz-results-summary";
  const left = document.createElement("span");
  left.className = "quiz-summary-left";
  const titleSpan = document.createElement("span");
  titleSpan.textContent = "Quick Quiz";
  const statusBadge = document.createElement("span");
  statusBadge.className = "badge";
  statusBadge.textContent = isCompleted ? `${quiz.score} / ${quiz.total}` : "In progress";
  left.append(titleSpan, statusBadge);

  const toggleLabel = document.createElement("span");
  toggleLabel.className = "quiz-summary-toggle";
  summary.append(left, toggleLabel);
  details.append(summary);

  const body = document.createElement("div");
  body.className = "quiz-results-body";
  if (isCompleted) {
    const retakeRow = document.createElement("div");
    retakeRow.className = "recs-details-bar";
    const retakeNote = document.createElement("span");
    retakeNote.className = "muted tiny";
    retakeNote.textContent = "Saved quiz results";
    const retakeBtn = document.createElement("button");
    retakeBtn.type = "button";
    retakeBtn.className = "btn btn-ai btn-sm";
    setLabelWithRobotIcon(retakeBtn, "New quiz");
    retakeBtn.addEventListener("click", () => startLessonQuiz({ forceNew: true }));
    retakeRow.append(retakeNote, retakeBtn);
    body.append(retakeRow);
  }

  const questionsStack = document.createElement("div");
  questionsStack.className = "quiz-questions-stack";
  body.append(questionsStack);

  details.append(body);
  details.addEventListener("toggle", () => {
    syncLessonActionTilesExpanded();
    scheduleScrollJumpSync();
  });
  els.lessonQuizPanel.append(details);
  const targetContainer = questionsStack;

  const localAnswers = {};
  const gradedMap = quiz.answers || {};

  for (const q of quiz.questions || []) {
    const qCard = document.createElement("div");
    qCard.className = "quiz-question-card";
    const promptEl = document.createElement("strong");
    renderInlineMarkdown(promptEl, q.prompt);
    qCard.append(promptEl);

    const g = gradedMap[q.id] || null;

    if (q.type === "mc") {
      const optsWrap = document.createElement("div");
      optsWrap.className = "quiz-options-list";
      (q.options || []).forEach((optText, idx) => {
        const optBtn = document.createElement("button");
        optBtn.type = "button";
        optBtn.className = "quiz-opt-btn";
        const optSpan = document.createElement("span");
        renderInlineMarkdown(optSpan, optText);
        optBtn.append(optSpan);
        if (isCompleted && g) {
          optBtn.disabled = true;
          if (idx === g.correct_index) optBtn.classList.add("correct");
          else if (idx === g.chosen_index && !g.correct) optBtn.classList.add("wrong");
        } else {
          optBtn.addEventListener("click", () => {
            localAnswers[q.id] = idx;
            optsWrap.querySelectorAll(".quiz-opt-btn").forEach((b, bIdx) => {
              b.classList.toggle("selected", bIdx === idx);
            });
          });
        }
        optsWrap.append(optBtn);
      });
      qCard.append(optsWrap);
    } else if (isCompleted && g) {
      const submitted = String(g.answer || "").trim();
      if (submitted) {
        const ansBox = document.createElement("div");
        ansBox.className = "quiz-submitted-answer";
        const ansLbl = document.createElement("span");
        ansLbl.className = "muted tiny";
        ansLbl.textContent = "Your answer";
        const ansText = document.createElement("p");
        ansText.textContent = submitted;
        ansBox.append(ansLbl, ansText);
        qCard.append(ansBox);
      }
    } else {
      const hintLine = document.createElement("span");
      hintLine.className = "muted tiny";
      hintLine.textContent = "Optional 1-sentence answer (leave blank to skip).";
      qCard.append(hintLine);

      const ta = disableAutofill(document.createElement("textarea"));
      ta.rows = 2;
      ta.placeholder = "In one sentence...";
      ta.setAttribute("aria-label", q.prompt);
      ta.addEventListener("input", () => {
        localAnswers[q.id] = ta.value;
      });
      qCard.append(ta);
    }

    if (isCompleted && g) {
      const fb = document.createElement("div");
      fb.className = "quiz-feedback";

      const fbHead = document.createElement("div");
      fbHead.className = "quiz-feedback-head";

      const verdict = document.createElement("span");
      let verdictTone = "is-muted";
      let verdictText = "";
      let verdictIcon = "";
      if (q.type === "mc") {
        verdictTone = g.correct ? "is-ok" : "is-danger";
        verdictText = g.correct ? "Correct" : "Missed";
        verdictIcon = g.correct ? "check" : "x";
      } else if (g.verdict === "strong") {
        verdictTone = "is-ok";
        verdictText = "Strong grasp";
        verdictIcon = "check";
      } else if (g.verdict === "partial") {
        verdictTone = "is-warn";
        verdictText = "Partially there";
      } else if (g.verdict === "skipped") {
        verdictTone = "is-muted";
        verdictText = "Skipped";
      } else {
        verdictTone = "is-danger";
        verdictText = "Needs review";
        verdictIcon = "x";
      }
      verdict.className = `quiz-verdict ${verdictTone}`;
      if (verdictIcon) verdict.append(makeUiIcon(verdictIcon));
      const vLabel = document.createElement("span");
      vLabel.textContent = verdictText;
      verdict.append(vLabel);

      fbHead.append(verdict);

      if (state.memoryEnabled) {
        const remBtn = document.createElement("button");
        remBtn.type = "button";
        remBtn.className = "quiz-remember-btn";
        const remLabel = document.createElement("span");
        remLabel.textContent = "Remember";
        remBtn.append(makeUiIcon("memory"), remLabel);
        remBtn.addEventListener("click", () => {
          const sourceUrl = lsn?.id
            ? `${window.location.origin}/#lesson=${encodeURIComponent(lsn.id)}`
            : "";
          void openRememberDialog({
            front: q.card_front || q.prompt,
            back: q.card_back || q.explanation,
            defaultDeck: lsn?.domain_name || "General",
            sourceId: lsn?.id || "",
            sourceRef: { quiz_id: quiz.id, question_id: q.id },
            sourceLabel: lsn?.title || "Quick Quiz",
            sourceUrl,
            apiFetch: apiJson,
            onSaved: (createdCard) => {
              if (createdCard && lsn && state.activeLesson?.id === lsn.id) {
                state.activeLesson.cards = state.activeLesson.cards || [];
                const norm = {
                  ...createdCard,
                  lesson_id: lsn.id,
                  section_id: "",
                  memory_origin: state.memoryOrigin,
                };
                if (!state.activeLesson.cards.some((c) => c.id === norm.id)) {
                  state.activeLesson.cards.push(norm);
                }
                appHooks.refreshActiveLessonCues({ openLessonCues: true });
              }
              state.dueCount += 1;
              state.totalCards += 1;
              updateDueBadges();
              const savedBadge = document.createElement("span");
              savedBadge.className = "pill pill-ok";
              const sLbl = document.createElement("span");
              sLbl.textContent = "Saved";
              savedBadge.append(makeCheckSvg(), sLbl);
              remBtn.replaceWith(savedBadge);
            },
            onUndone: (cardId) => {
              if (state.activeLesson && Array.isArray(state.activeLesson.cards)) {
                state.activeLesson.cards = state.activeLesson.cards.filter((c) => c.id !== cardId);
                appHooks.refreshActiveLessonCues();
              }
              state.dueCount = Math.max(0, state.dueCount - 1);
              state.totalCards = Math.max(0, state.totalCards - 1);
              updateDueBadges();
            },
          });
        });
        fbHead.append(remBtn);
      }

      const expP = document.createElement("p");
      expP.className = "quiz-feedback-body";
      renderInlineMarkdown(
        expP,
        q.type === "mc" ? g.explanation : `${g.feedback} ${g.ideal_takeaway || ""}`.trim(),
      );

      fb.append(fbHead, expP);
      qCard.append(fb);
    }

    targetContainer.append(qCard);
  }

  if (!isCompleted) {
    const submitBtn = document.createElement("button");
    submitBtn.type = "button";
    submitBtn.className = "btn btn-primary";
    submitBtn.textContent = "Check Answers";
    submitBtn.addEventListener("click", async () => {
      submitBtn.disabled = true;
      submitBtn.textContent = "Grading...";
      try {
        const res = await apiJson(`/api/quizzes/${encodeURIComponent(quiz.id)}/submit`, {
          method: "POST",
          body: { answers: localAnswers },
        });
        if (state.activeLesson) {
          state.activeLesson.quiz = res.quiz;
          state.activeLesson.status = "completed";
          els.lessonStatusBadge.hidden = false;
          renderFinishButton(true);
        }
        renderQuizPanel(res.quiz, { expandCompleted: true });
      } catch (err) {
        submitBtn.disabled = false;
        submitBtn.textContent = "Check Answers";
        showToast(err.message, { tone: "danger" });
      }
    });
    targetContainer.append(submitBtn);
  }
  syncLessonActionTilesExpanded();
  scheduleScrollJumpSync();
}

export async function generateLessonCardsPanel() {
  const lsn = state.activeLesson;
  if (!lsn) return;
  if (!state.memoryEnabled) {
    showToast("Memory is not connected.", { tone: "warm", durationMs: 2400 });
    return;
  }
  els.lessonCardsPanel.hidden = false;
  els.lessonCardsPanel.replaceChildren();
  const loading = document.createElement("p");
  loading.className = "muted";
  loading.textContent = "Generating flashcards from this lesson...";
  els.lessonCardsPanel.append(loading);
  scrollIntoViewSafe(els.lessonCardsPanel, { block: "nearest" });

  let drafts = [];
  try {
    const res = await apiJson(`/api/lessons/${encodeURIComponent(lsn.id)}/cards/generate`, {
      method: "POST",
    });
    drafts = res.cards || [];
  } catch (err) {
    els.lessonCardsPanel.replaceChildren();
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err.message;
    els.lessonCardsPanel.append(errP);
    return;
  }

  els.lessonCardsPanel.replaceChildren();
  const head = document.createElement("div");
  head.className = "section-bar";
  const h3 = document.createElement("h3");
  h3.textContent = "Suggested Flashcards";
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn btn-ghost btn-sm";
  closeBtn.textContent = "Dismiss";
  closeBtn.addEventListener("click", () => {
    els.lessonCardsPanel.hidden = true;
    els.lessonCardsPanel.replaceChildren();
  });
  head.append(h3, closeBtn);
  els.lessonCardsPanel.append(head);

  // Target Memory deck picker
  const defaultDeck = (lsn.domain_name || "General").trim() || "General";
  const deckRow = document.createElement("div");
  deckRow.className = "tb-remember-field";
  const deckLbl = document.createElement("label");
  deckLbl.className = "field-label";
  const deckId = `gen-cards-deck-${Math.random().toString(36).slice(2, 7)}`;
  deckLbl.htmlFor = deckId;
  deckLbl.textContent = "Save to Memory deck";

  const deckSelect = document.createElement("select");
  deckSelect.id = deckId;
  deckSelect.setAttribute("aria-label", "Target Memory deck");
  const defOpt = document.createElement("option");
  defOpt.value = defaultDeck;
  defOpt.textContent = defaultDeck;
  const newOpt = document.createElement("option");
  newOpt.value = NEW_DECK_SENTINEL;
  newOpt.textContent = "+ New deck…";
  deckSelect.append(defOpt, newOpt);

  const newDeckInput = disableAutofill(document.createElement("input"));
  newDeckInput.type = "text";
  newDeckInput.maxLength = 80;
  newDeckInput.placeholder = "New deck name";
  newDeckInput.hidden = true;
  newDeckInput.setAttribute("aria-label", "New deck name");

  deckSelect.addEventListener("change", () => {
    const isNew = deckSelect.value === NEW_DECK_SENTINEL;
    newDeckInput.hidden = !isNew;
    if (isNew) focusIfFinePointer(newDeckInput);
  });

  deckRow.append(deckLbl, deckSelect, newDeckInput);
  els.lessonCardsPanel.append(deckRow);

  void fetchMemoryDecks({ apiFetch: apiJson }).then(({ decks }) => {
    const seen = new Set();
    const names = [];
    for (const d of decks) {
      const name = String(d?.name || "").trim();
      if (!name || seen.has(name.toLowerCase())) continue;
      seen.add(name.toLowerCase());
      names.push(name);
    }
    if (!seen.has(defaultDeck.toLowerCase())) {
      names.unshift(defaultDeck);
    }
    const prev = deckSelect.value;
    deckSelect.replaceChildren();
    for (const name of names) {
      const opt = document.createElement("option");
      opt.value = name;
      opt.textContent = name;
      deckSelect.append(opt);
    }
    const addNew = document.createElement("option");
    addNew.value = NEW_DECK_SENTINEL;
    addNew.textContent = "+ New deck…";
    deckSelect.append(addNew);
    if (prev === NEW_DECK_SENTINEL) {
      deckSelect.value = NEW_DECK_SENTINEL;
    } else {
      const matched = names.find((n) => n.toLowerCase() === defaultDeck.toLowerCase());
      deckSelect.value = matched || names[0] || defaultDeck;
    }
  });

  const list = document.createElement("div");
  list.className = "generated-cards-list";
  const entries = [];

  drafts.forEach((d, idx) => {
    const item = document.createElement("div");
    item.className = "gen-card-item is-selected";

    const checkLabel = document.createElement("label");
    checkLabel.className = "gen-card-check";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = true;
    const lblText = document.createElement("span");
    lblText.textContent = `Card ${idx + 1}`;
    checkLabel.append(cb, lblText);
    cb.addEventListener("change", () => {
      item.classList.toggle("is-selected", cb.checked);
    });

    const preview = buildCardPreviewSurface({
      front: d.front || "",
      back: d.back || "",
      hint: d.hint || "",
    });
    preview.addEventListener("click", () => {
      cb.checked = !cb.checked;
      item.classList.toggle("is-selected", cb.checked);
    });

    item.append(checkLabel, preview);
    list.append(item);
    entries.push({
      cb,
      front: (d.front || "").trim(),
      back: (d.back || "").trim(),
      hint: (d.hint || "").trim(),
    });
  });

  const saveAllBtn = document.createElement("button");
  saveAllBtn.type = "button";
  saveAllBtn.className = "btn btn-primary";
  saveAllBtn.textContent = "Save Selected to Memory";
  saveAllBtn.addEventListener("click", async () => {
    const selected = entries
      .filter((e) => e.cb.checked && e.front && e.back)
      .map((e) => ({
        front: e.front,
        back: e.back,
        hint: e.hint,
      }));
    if (!selected.length) {
      showToast("Select at least one card to save.", { tone: "warm" });
      return;
    }
    const targetDeck =
      deckSelect.value === NEW_DECK_SENTINEL
        ? newDeckInput.value.trim() || defaultDeck
        : deckSelect.value.trim() || defaultDeck;
    const sourceUrl = `${window.location.origin}/#lesson=${encodeURIComponent(lsn.id)}`;

    saveAllBtn.disabled = true;
    saveAllBtn.textContent = "Saving...";
    try {
      const res = await apiJson("/api/memory/cards/bulk", {
        method: "POST",
        body: {
          deck: targetDeck,
          cards: selected.map((c) => ({
            deck: targetDeck,
            card_type: "basic",
            front: c.front,
            back: c.back,
            hint: c.hint,
            source_id: lsn.id,
            source_label: lsn.title,
            source_url: sourceUrl,
          })),
        },
      });
      const createdCards = Array.isArray(res?.cards) ? res.cards : [];
      const saved = createdCards.length || Number(res?.created || selected.length);
      if (state.activeLesson?.id === lsn.id && createdCards.length) {
        state.activeLesson.cards = state.activeLesson.cards || [];
        for (const card of createdCards) {
          const norm = {
            ...card,
            lesson_id: lsn.id,
            section_id: "",
            memory_origin: state.memoryOrigin,
          };
          if (!state.activeLesson.cards.some((existing) => existing.id === norm.id)) {
            state.activeLesson.cards.push(norm);
          }
        }
      }
      state.dueCount += saved;
      state.totalCards += saved;
      updateDueBadges();
      appHooks.refreshActiveLessonCues({ openLessonCues: true });
      els.lessonCardsPanel.hidden = true;
      els.lessonCardsPanel.replaceChildren();
      showToast(
        `Saved ${saved} card${saved === 1 ? "" : "s"} to “${targetDeck}” in Memory.`,
        { durationMs: 2600 },
      );
    } catch (err) {
      saveAllBtn.disabled = false;
      saveAllBtn.textContent = "Save Selected to Memory";
      showToast(err.message, { tone: "danger" });
    }
  });

  els.lessonCardsPanel.append(list, saveAllBtn);
}

export async function startLessonQuiz({ forceNew = false } = {}) {
  const lsn = state.activeLesson;
  if (!lsn || state.quizLoading) return;

  if (!forceNew && lsn.quiz) {
    let details = els.lessonQuizPanel.querySelector(":scope > .quiz-results-details");
    if (!details || els.lessonQuizPanel.hidden) {
      renderQuizPanel(lsn.quiz, { expandCompleted: false, expandActive: false });
      details = els.lessonQuizPanel.querySelector(":scope > .quiz-results-details");
    }
    if (details) {
      details.open = !details.open;
      if (details.open) {
        scrollIntoViewSafe(els.lessonQuizPanel, { block: "nearest" });
      }
    }
    syncLessonActionTilesExpanded();
    scheduleScrollJumpSync();
    return;
  }

  state.quizLoading = true;
  els.lessonQuizPanel.hidden = false;
  els.lessonQuizPanel.replaceChildren();
  const p = document.createElement("p");
  p.className = "muted recs-status-msg";
  p.textContent = "Generating quiz...";
  els.lessonQuizPanel.append(p);
  scrollIntoViewSafe(els.lessonQuizPanel, { block: "nearest" });
  scheduleScrollJumpSync();

  try {
    const res = await apiJson(`/api/lessons/${encodeURIComponent(lsn.id)}/quiz`, { method: "POST" });
    lsn.quiz = res.quiz;
    renderQuizPanel(res.quiz, { expandActive: true });
  } catch (err) {
    els.lessonQuizPanel.replaceChildren();
    const wrap = document.createElement("div");
    wrap.className = "recs-status-wrap";
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err.message;
    wrap.append(errP);
    els.lessonQuizPanel.append(wrap);
    scheduleScrollJumpSync();
  } finally {
    state.quizLoading = false;
  }
}
