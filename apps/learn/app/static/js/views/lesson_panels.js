/* Learn — End-of-Lesson Quick Quiz, Inline Card Draft & Batch Card Generator */

import { disableAutofill, scrollIntoViewSafe, showToast } from "toolbox-ui";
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
import { state } from "../state.js";
import { syncLessonActionTilesExpanded } from "./recommendations.js";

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

export async function openInlineCardDraft(mountEl, ctx) {
  // Toggle closed if already open on this mount
  if (mountEl.childElementCount > 0) {
    mountEl.replaceChildren();
    return;
  }

  mountEl.replaceChildren();
  const box = document.createElement("div");
  box.className = "inline-card-draft";
  const loading = document.createElement("div");
  loading.className = "muted tiny";
  loading.textContent = "Preparing card preview...";
  box.append(loading);
  mountEl.append(box);

  let draft = { front: "", back: "", hint: "" };
  try {
    if (ctx.prefillFront && ctx.prefillBack) {
      draft = { front: ctx.prefillFront, back: ctx.prefillBack, hint: ctx.prefillHint || "" };
    } else {
      const res = await apiJson("/api/cards/draft", {
        method: "POST",
        body: {
          lesson_id: ctx.lessonId || "",
          section_id: ctx.sectionId || "",
          source_heading: ctx.sourceHeading || "",
          source_text: ctx.sourceText || "",
        },
      });
      draft = res.draft || draft;
    }
  } catch (err) {
    box.replaceChildren();
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err.message;
    box.append(errP);
    return;
  }

  box.replaceChildren();
  const title = document.createElement("div");
  title.className = "card-preview-label";
  title.textContent = "Flashcard preview";

  const preview = buildCardPreviewSurface(draft);

  const btnRow = document.createElement("div");
  btnRow.className = "inline-card-draft-actions";
  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn btn-ghost btn-sm";
  cancelBtn.textContent = "Cancel";
  cancelBtn.addEventListener("click", () => mountEl.replaceChildren());

  const saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "btn btn-primary btn-sm";
  saveBtn.textContent = "Save Card";
  saveBtn.addEventListener("click", async () => {
    const f = (draft.front || "").trim();
    const b = (draft.back || "").trim();
    if (!f || !b) return;
    saveBtn.disabled = true;
    saveBtn.textContent = "Saving...";
    try {
      await apiJson("/api/cards", {
        method: "POST",
        body: {
          front: f,
          back: b,
          hint: (draft.hint || "").trim(),
          lesson_id: ctx.lessonId || null,
          section_id: ctx.sectionId || "",
          domain_key: ctx.domainKey || "general",
          domain_name: ctx.domainName || "General",
          lesson_title: ctx.lessonTitle || "",
          media_id: ctx.mediaId || "",
          svg_markup: ctx.svgMarkup || "",
        },
      });
      state.dueCount += 1;
      state.totalCards += 1;
      updateDueBadges();
      mountEl.replaceChildren();
      if (typeof ctx.onSaved === "function") ctx.onSaved();
      showToast("Saved to your Review deck.", { durationMs: 2600 });
    } catch (err) {
      saveBtn.disabled = false;
      saveBtn.textContent = "Save Card";
      showToast(err.message);
    }
  });

  btnRow.append(cancelBtn, saveBtn);
  box.append(title, preview, btnRow);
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
    const draftMount = document.createElement("div");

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
      hintLine.textContent = "Optional 1-sentence synthesis (leave blank to skip when scrolling one-handed).";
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

      const remBtn = document.createElement("button");
      remBtn.type = "button";
      remBtn.className = "quiz-remember-btn";
      const remLabel = document.createElement("span");
      remLabel.textContent = "Remember";
      remBtn.append(makeUiIcon("bookmark"), remLabel);
      remBtn.addEventListener("click", () =>
        openInlineCardDraft(draftMount, {
          lessonId: lsn?.id,
          domainKey: lsn?.domain_key,
          domainName: lsn?.domain_name,
          lessonTitle: lsn?.title,
          prefillFront: q.card_front || q.prompt,
          prefillBack: q.card_back || q.explanation,
          onSaved: () => {
            const savedBadge = document.createElement("span");
            savedBadge.className = "pill pill-ok";
            const sLbl = document.createElement("span");
            sLbl.textContent = "Saved";
            savedBadge.append(makeCheckSvg(), sLbl);
            remBtn.replaceWith(savedBadge);
          },
        }),
      );

      fbHead.append(verdict, remBtn);

      const expP = document.createElement("p");
      expP.className = "quiz-feedback-body";
      renderInlineMarkdown(
        expP,
        q.type === "mc" ? g.explanation : `${g.feedback} ${g.ideal_takeaway || ""}`.trim(),
      );

      fb.append(fbHead, expP);
      qCard.append(fb, draftMount);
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
        showToast(err.message);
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
    entries.push({ cb, front: (d.front || "").trim(), back: (d.back || "").trim(), hint: (d.hint || "").trim() });
  });

  const saveAllBtn = document.createElement("button");
  saveAllBtn.type = "button";
  saveAllBtn.className = "btn btn-primary";
  saveAllBtn.textContent = "Save Selected Cards";
  saveAllBtn.addEventListener("click", async () => {
    const selected = entries
      .filter((e) => e.cb.checked && e.front && e.back)
      .map((e) => ({
        front: e.front,
        back: e.back,
        hint: e.hint,
      }));
    if (!selected.length) {
      showToast("Select at least one card to save.");
      return;
    }
    saveAllBtn.disabled = true;
    saveAllBtn.textContent = "Saving...";
    let saved = 0;
    try {
      const firstMediaId = (lsn.media && lsn.media[0]?.id) || "";
      for (const c of selected) {
        await apiJson("/api/cards", {
          method: "POST",
          body: {
            front: c.front,
            back: c.back,
            hint: c.hint,
            lesson_id: lsn.id,
            domain_key: lsn.domain_key,
            domain_name: lsn.domain_name,
            lesson_title: lsn.title,
            media_id: saved === 0 ? firstMediaId : "",
          },
        });
        saved += 1;
      }
      state.dueCount += saved;
      state.totalCards += saved;
      updateDueBadges();
      els.lessonCardsPanel.hidden = true;
      els.lessonCardsPanel.replaceChildren();
      showToast(`Saved ${saved} card${saved === 1 ? "" : "s"} to your Review deck.`, { durationMs: 2600 });
    } catch (err) {
      saveAllBtn.disabled = false;
      saveAllBtn.textContent = "Save Selected Cards";
      showToast(err.message);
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
