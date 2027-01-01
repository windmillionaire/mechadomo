/* Decisions — Guided Mode Step Renderers (Frame, Options, Priorities, Rank, Check, Decide) */

import { showToast, tbIcon } from "toolbox-ui";
import { api, patchDecisionQuiet, setCurrentBundle } from "../api.js";
import {
  composeFrameAnswer,
  makeChoiceChip,
  makeDisclosureSummary,
  makeInput,
  makeTextarea,
  setLabelWithRobotIcon,
  splitFrameAnswer,
  stepCardHead,
} from "../dom.js";
import { openPairwiseDialog } from "../modals/dialogs.js";
import { appHooks, guideKey, runtime, state } from "../state.js";
import { renderCommitStep } from "./commit.js";
import {
  applyGuidedRank,
  buildGuideCard,
  buildSuggestionRow,
  loadGuide,
  rankAnswersFor,
  rankPairKey,
  rankQuestionsComplete,
  saveFrameAnswer,
  trackStep1Save,
} from "./guided_core.js";
import { renderDeepCriteriaStep, renderDeepOptionsStep } from "./options_criteria.js";
import { renderGutCheckCard, renderOneCriterionScorer, renderStandingsCard } from "./scoring.js";
import { detectPreferenceCycles, orderCycleChain, seriesIndexForCriterion } from "./sensitivity.js";
import { PARKED_KIND_META, parkThoughtFromGuide } from "./worries_jar.js";

let _guidedQuestionInput = null;

// Step 1 · Frame
export function renderGuidedFrameStep(container, dec) {
  const card = document.createElement("div");
  card.className = "card";
  card.append(stepCardHead("Step 1 · What decision needs to be made?", "State the core decision."));

  const qField = document.createElement("div");
  qField.className = "field";
  const qIn = makeTextarea("e.g. Transfer schools this fall?", 1, "guided-question-input tb-autogrow");
  qIn.setAttribute("aria-label", "Decision question");
  _guidedQuestionInput = qIn;
  qIn.value = dec.title || "";
  qIn.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      qIn.blur();
    }
  });
  qIn.addEventListener("input", () => {
    if (runtime.guidedSaveTimer) clearTimeout(runtime.guidedSaveTimer);
    const val = qIn.value.replace(/[\r\n]+/g, " ").replace(/\s{2,}/g, " ").trim();
    dec.title = val;
    appHooks.syncStepFooter();
    runtime.guidedPendingTitle = { decId: dec.id, val };
    runtime.guidedSaveTimer = window.setTimeout(() => {
      runtime.guidedSaveTimer = null;
      runtime.guidedPendingTitle = null;
      if (val) trackStep1Save(patchDecisionQuiet(state.currentDecision || dec, { title: val }).catch(() => {}));
    }, 500);
  });
  qField.append(qIn);
  card.append(qField);

  // Static reversibility question (sets pace expectations without a Quick/Deep choice)
  const revWrap = document.createElement("div");
  revWrap.className = "guide-q";
  const revLbl = document.createElement("p");
  revLbl.className = "guide-q-text";
  revLbl.textContent = "How easy would this be to undo?";
  const revChips = document.createElement("div");
  revChips.className = "choice-chips";
  for (const [val, label] of [
    ["two_way", "Easy"],
    ["costly", "Costly"],
    ["one_way", "Hard"],
  ]) {
    revChips.append(
      makeChoiceChip(label, dec.reversibility === val, async () => {
        try {
          await trackStep1Save(patchDecisionQuiet(state.currentDecision || dec, { reversibility: val }, { rerender: true }));
        } catch (err) {
          showToast(err.message || "Could not save.");
        }
      }),
    );
  }
  revWrap.append(revLbl, revChips);
  card.append(revWrap);

  const extra = document.createElement("details");
  extra.className = "tb-disclosure";
  extra.open = Boolean((dec.brain_dump || "").trim());
  const sum = makeDisclosureSummary("Optional details", "notes, deadline, boundaries");
  const body = document.createElement("div");
  body.className = "disclosure-body";

  const queueGuidedFieldSave = (fieldName, val, { immediate = false } = {}) => {
    dec[fieldName] = val;
    const prev = runtime.guidedFieldTimers.get(fieldName);
    if (prev) clearTimeout(prev.timer);
    if (immediate) {
      runtime.guidedFieldTimers.delete(fieldName);
      trackStep1Save(patchDecisionQuiet(state.currentDecision || dec, { [fieldName]: val }).catch(() => {}));
      return;
    }
    const timer = window.setTimeout(() => {
      runtime.guidedFieldTimers.delete(fieldName);
      trackStep1Save(patchDecisionQuiet(state.currentDecision || dec, { [fieldName]: val }).catch(() => {}));
    }, 500);
    runtime.guidedFieldTimers.set(fieldName, { decId: dec.id, val, timer });
  };

  const dumpField = document.createElement("div");
  dumpField.className = "field";
  const dumpId = `guided-dump-${dec.id}`;
  const dumpLbl = document.createElement("label");
  dumpLbl.htmlFor = dumpId;
  dumpLbl.textContent = "Notes or context";
  const dumpTa = makeTextarea("Thoughts, constraints, or gut feelings", 3, "tb-autogrow commit-reason-input");
  dumpTa.id = dumpId;
  dumpTa.name = "brain_dump";
  dumpTa.value = dec.brain_dump || "";
  dumpTa.addEventListener("input", () => queueGuidedFieldSave("brain_dump", dumpTa.value));
  dumpTa.addEventListener("change", () => queueGuidedFieldSave("brain_dump", dumpTa.value, { immediate: true }));
  dumpField.append(dumpLbl, dumpTa);

  const barField = document.createElement("div");
  barField.className = "field";
  const barId = `guided-good-enough-${dec.id}`;
  const barLbl = document.createElement("label");
  barLbl.htmlFor = barId;
  barLbl.textContent = "Minimum bar";
  const barIn = makeInput("text", "e.g. Workable for one year");
  barIn.id = barId;
  barIn.name = "good_enough_bar";
  barIn.value = dec.good_enough_bar || "";
  barIn.addEventListener("input", () => queueGuidedFieldSave("good_enough_bar", barIn.value));
  barIn.addEventListener("change", () =>
    queueGuidedFieldSave("good_enough_bar", barIn.value, { immediate: true }),
  );
  barField.append(barLbl, barIn);

  const dlField = document.createElement("div");
  dlField.className = "field";
  const dlId = `guided-deadline-${dec.id}`;
  const dlLbl = document.createElement("label");
  dlLbl.htmlFor = dlId;
  dlLbl.textContent = "Deadline";
  const dlIn = makeInput("text", "e.g. March 15");
  dlIn.id = dlId;
  dlIn.name = "deadline";
  dlIn.value = dec.deadline || "";
  dlIn.addEventListener("input", () => queueGuidedFieldSave("deadline", dlIn.value));
  dlIn.addEventListener("change", () => queueGuidedFieldSave("deadline", dlIn.value, { immediate: true }));
  dlField.append(dlLbl, dlIn);

  const oosField = document.createElement("div");
  oosField.className = "field";
  const oosId = `guided-out-of-scope-${dec.id}`;
  const oosLbl = document.createElement("label");
  oosLbl.htmlFor = oosId;
  oosLbl.textContent = "Not trying to solve right now";
  const oosIn = makeInput("text", "e.g. Long-term 10-year plan");
  oosIn.id = oosId;
  oosIn.name = "out_of_scope";
  oosIn.value = dec.out_of_scope || "";
  oosIn.addEventListener("input", () => queueGuidedFieldSave("out_of_scope", oosIn.value));
  oosIn.addEventListener("change", () =>
    queueGuidedFieldSave("out_of_scope", oosIn.value, { immediate: true }),
  );
  oosField.append(oosLbl, oosIn);

  body.append(dumpField, barField, dlField, oosField);
  extra.append(sum, body);
  card.append(extra);
  container.append(card);

  container.append(
    buildGuideCard(dec, "frame", (slot, data, cur) => {
      const restated = (data.restated_question || "").trim();
      if (restated && restated.toLowerCase() !== (cur.title || "").trim().toLowerCase()) {
        const row = document.createElement("div");
        row.className = "guide-suggestion";
        const txt = document.createElement("span");
        txt.textContent = `A sharper version: “${restated}”`;
        const use = document.createElement("button");
        use.type = "button";
        use.className = "btn btn-secondary btn-sm";
        use.textContent = "Use this wording";
        use.addEventListener("click", async () => {
          if (runtime.guidedSaveTimer) {
            clearTimeout(runtime.guidedSaveTimer);
            runtime.guidedSaveTimer = null;
            runtime.guidedPendingTitle = null;
          }
          const input = _guidedQuestionInput;
          if (input?.isConnected) input.value = restated.slice(0, 160);
          try {
            await trackStep1Save(patchDecisionQuiet(cur, { title: restated.slice(0, 160) }));
          } catch (err) {
            showToast(err.message || "Could not update the question.");
          }
        });
        row.append(txt, use);
        slot.append(row);
      }
      const answers = cur.guided?.frame_answers || {};
      for (const q of data.questions || []) {
        const wrap = document.createElement("div");
        wrap.className = "guide-q";
        const lbl = document.createElement("p");
        lbl.className = "guide-q-text";
        lbl.textContent = q.question;
        const chips = document.createElement("div");
        chips.className = "choice-chips";
        const current = answers[q.question] || "";
        const parsed = splitFrameAnswer(current, q.choices || []);
        const other = makeInput(
          "text",
          parsed.choice ? "Add context (optional)…" : "Add note or answer in your words…",
        );
        other.className = `choice-other${parsed.note ? " has-value" : ""}`;
        other.setAttribute("aria-label", `${q.question} — add context or answer in your words`);
        other.value = parsed.note;

        for (const choice of q.choices || []) {
          chips.append(
            makeChoiceChip(choice, parsed.choice === choice, () => {
              const prevTimer = runtime.frameNoteTimers.get(q.question);
              if (prevTimer) {
                clearTimeout(prevTimer.timer);
                runtime.frameNoteTimers.delete(q.question);
              }
              const nextChoice = parsed.choice === choice ? "" : choice;
              const combined = composeFrameAnswer(nextChoice, other.value.trim());
              saveFrameAnswer(cur, q.question, combined, { refresh: true });
            }),
          );
        }

        const queueNoteSave = (immediate = false) => {
          const noteVal = other.value.trim();
          other.classList.toggle("has-value", Boolean(noteVal));
          const latestCur = state.currentDecision?.id === cur.id ? state.currentDecision : cur;
          const latestParsed = splitFrameAnswer((latestCur.guided?.frame_answers || {})[q.question] || "", q.choices || []);
          const combined = composeFrameAnswer(latestParsed.choice, noteVal);
          const prev = runtime.frameNoteTimers.get(q.question);
          if (prev) clearTimeout(prev.timer);
          if (immediate) {
            runtime.frameNoteTimers.delete(q.question);
            saveFrameAnswer(latestCur, q.question, combined, { refresh: false });
          } else {
            const timer = window.setTimeout(() => {
              runtime.frameNoteTimers.delete(q.question);
              saveFrameAnswer(latestCur, q.question, combined, { refresh: false });
            }, 450);
            runtime.frameNoteTimers.set(q.question, { decId: cur.id, val: combined, timer });
          }
        };
        other.addEventListener("input", () => queueNoteSave(false));
        other.addEventListener("change", () => queueNoteSave(true));
        chips.append(other);
        wrap.append(lbl, chips);
        slot.append(wrap);
      }
    },
    {
      promptLabel: "Help frame this",
      promptHint: "Get a sharper phrasing and 2–3 quick clarifying questions.",
    }),
  );
}

// Step 2 · Options (single unified AI call: triggered via bottom Next or explicit Guide button)
export function renderGuidedOptionsStep(container, dec) {
  const opts = dec.options || [];
  const initialDrafting = opts.length === 0 && state.guideLoading.has(guideKey(dec.id, "options"));

  container.append(
    buildGuideCard(
      dec,
      "options",
      (slot, data, cur) => {
        const have = new Set((cur.options || []).map((o) => o.title.trim().toLowerCase()));
        const fresh = (data.suggestions || []).filter((s) => !have.has(s.title.trim().toLowerCase()));
        for (const s of fresh) slot.append(buildSuggestionRow(cur, s.why, s.title, s.summary, "option"));
      },
      {
        refreshLabel: opts.length > 0 ? "Spot what's missing" : "Draft starter options",
        promptLabel: opts.length > 0 ? "Spot what's missing" : "Draft starter options",
        promptHint:
          opts.length > 0
            ? "Check your options for blind spots or middle-ground paths."
            : "Draft starter options from your question and notes.",
      },
    ),
  );
  if (!initialDrafting) {
    renderDeepOptionsStep(container, dec, { guided: true });
  }
}

// Step 3 · Priorities (single unified AI call: triggered via bottom Next or explicit Guide button)
export function renderGuidedPrioritiesStep(container, dec) {
  const crits = dec.criteria || [];
  const initialDrafting = crits.length === 0 && state.guideLoading.has(guideKey(dec.id, "priorities"));

  container.append(
    buildGuideCard(
      dec,
      "priorities",
      (slot, data, cur) => {
        const have = new Set((cur.criteria || []).map((c) => c.name.trim().toLowerCase()));
        const fresh = (data.suggestions || []).filter((s) => !have.has(s.name.trim().toLowerCase()));
        for (const s of fresh) slot.append(buildSuggestionRow(cur, s.why, s.name, s.description, "criterion"));
      },
      {
        refreshLabel: crits.length > 0 ? "Spot what's missing" : "Draft priorities",
        promptLabel: crits.length > 0 ? "Spot what's missing" : "Draft priorities",
        promptHint:
          crits.length > 0
            ? "Check your priorities for missing angles."
            : "Draft priorities that separate your options.",
      },
    ),
  );
  if (!initialDrafting) {
    renderDeepCriteriaStep(container, dec, { guided: true });
  }
}

function appendPrioritySlidersSection(slot, cur, { hasQuestions = false } = {}) {
  const res = document.createElement("div");
  res.className = "rank-result";
  const h = document.createElement("p");
  h.className = "eyebrow";
  h.textContent = hasQuestions ? "Priority weights (1–5)" : "Priority weights (1–5)";
  res.append(h);

  const criteria = cur.criteria || [];
  const origIdxMap = new Map(criteria.map((c, idx) => [c.id, idx]));
  const sorted = criteria.toSorted((a, b) => Number(b.weight) - Number(a.weight));

  const syncSliderVisual = (sliderEl, val) => {
    sliderEl.style.setProperty("--attr-min", sliderEl.min || "1");
    sliderEl.style.setProperty("--attr-max", sliderEl.max || "5");
    sliderEl.style.setProperty("--control-value", String(val));
    sliderEl.setAttribute("aria-valuetext", `${val} out of 5`);
  };

  for (const c of sorted) {
    const seriesIdx = seriesIndexForCriterion(origIdxMap.get(c.id) ?? 0);
    const cardItem = document.createElement("div");
    cardItem.className = "rank-slider-card";

    const sliderId = `rank-slider-${cur.id}-${c.id}`;
    const headRow = document.createElement("div");
    headRow.className = "rank-slider-head";

    const lbl = document.createElement("label");
    lbl.className = "rank-row-name";
    lbl.htmlFor = sliderId;
    const dot = document.createElement("span");
    dot.className = "swatch-dot";
    dot.style.background = `var(--tb-series-${seriesIdx})`;
    dot.setAttribute("aria-hidden", "true");
    const nameTxt = document.createElement("span");
    nameTxt.textContent = c.name;
    lbl.append(dot, nameTxt);

    const valEl = document.createElement("span");
    const paintValBadge = (w) => {
      valEl.className = `badge num rank-val${c.is_dealbreaker ? " badge-danger" : w >= 5 ? " badge-accent" : ""}`;
      valEl.textContent = c.is_dealbreaker ? `${w} / 5 · Must` : `${w} / 5`;
    };
    paintValBadge(Number(c.weight));

    headRow.append(lbl, valEl);

    const slider = makeInput("range");
    slider.id = sliderId;
    slider.className = "rank-slider tb-range";
    slider.min = "1";
    slider.max = "5";
    slider.step = "1";
    slider.value = String(c.weight);
    slider.style.setProperty("--slider-fill-color", `var(--tb-series-${seriesIdx})`);
    slider.setAttribute("aria-label", `Importance of ${c.name}`);
    syncSliderVisual(slider, Number(c.weight));

    slider.addEventListener("input", () => {
      const v = Number(slider.value);
      syncSliderVisual(slider, v);
      paintValBadge(v);
      c.weight = v;
    });
    slider.addEventListener("change", async () => {
      const v = Number(slider.value);
      try {
        const resp = await api(
          `/api/decisions/${encodeURIComponent(cur.id)}/criteria/${encodeURIComponent(c.id)}`,
          { method: "PATCH", body: { weight: v } },
        );
        if (state.currentDecision?.id === cur.id) {
          const keepStep = state.currentDecision.current_step;
          setCurrentBundle({ ...resp.decision, current_step: keepStep }, resp.analysis);
        }
      } catch (err) {
        showToast(err.message || "Could not update weight.");
      }
    });

    cardItem.append(headRow, slider);
    res.append(cardItem);
  }
  slot.append(res);
}

// Step 4 · Rank (forced choices only where priorities conflict)
export function renderGuidedRankStep(container, dec) {
  const crits = dec.criteria || [];
  const activeOpts = (dec.options || []).filter((o) => o.status === "active");
  if (crits.length < 2 || activeOpts.length < 2) {
    const warn = document.createElement("div");
    warn.className = "card";
    const p = document.createElement("p");
    p.textContent = "This step needs at least 2 options (Step 2) and 2 priorities (Step 3).";
    warn.append(p);
    container.append(warn);
    return;
  }

  container.append(
    buildGuideCard(
      dec,
      "rank",
      (slot, data, cur) => {
        const qs = data.questions || [];
        const answers = rankAnswersFor(cur);
        const critById = new Map((cur.criteria || []).map((c) => [c.id, c]));

        if (qs.length === 0) {
          const alt = document.createElement("div");
          alt.className = "calm-nudge";
          const t = document.createElement("span");
          t.className = "tiny";
          t.textContent = "Want to set the order anyway?";
          const b = document.createElement("button");
          b.type = "button";
          b.className = "btn btn-secondary btn-sm";
          b.textContent = "Compare every pair";
          b.addEventListener("click", () => openPairwiseDialog(cur));
          alt.append(t, b);
          slot.append(alt);
        }

        qs.forEach((q, idx) => {
          const key = rankPairKey(q.a_id, q.b_id);
          const picked = answers.get(key) || "";
          const block = document.createElement("div");
          block.className = `guide-forced${picked ? " answered" : ""}`;
          const count = document.createElement("span");
          count.className = "eyebrow";
          count.textContent = `${idx + 1} of ${qs.length}`;
          const prompt = document.createElement("p");
          prompt.className = "guide-q-text";
          prompt.textContent = q.prompt;
          const grid = document.createElement("div");
          grid.className = "pairwise-grid";
          for (const cid of [q.a_id, q.b_id]) {
            const crit = critById.get(cid);
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = `pairwise-choice${picked === cid ? " selected" : ""}`;
            btn.setAttribute("aria-pressed", String(picked === cid));
            const name = document.createElement("strong");
            name.textContent = crit?.name || (cid === q.a_id ? q.a_name : q.b_name);
            btn.append(name);
            if (crit?.description) {
              const d = document.createElement("span");
              d.className = "muted tiny";
              d.textContent = crit.description;
              btn.append(d);
            }
            btn.addEventListener("click", () => pick(cid));
            grid.append(btn);
          }
          const tie = document.createElement("button");
          tie.type = "button";
          tie.className = `btn btn-ghost btn-sm guide-tie${picked === "tie" ? " selected" : ""}`;
          tie.setAttribute("aria-pressed", String(picked === "tie"));
          tie.textContent = "About equal";
          tie.addEventListener("click", () => pick("tie"));
          block.append(count, prompt, grid, tie);
          slot.append(block);

          function pick(winner) {
            answers.set(key, winner);
            const allDone = qs.every((qq) => answers.has(rankPairKey(qq.a_id, qq.b_id)));
            appHooks.renderWorkbench();
            if (allDone) {
              applyGuidedRank(cur, qs);
            }
          }
        });

        // Intransitive preference cycle alert (surfaces backend intransitive_cycles)
        const savedRankAnswers = Array.isArray(cur.guided?.rank_answers) ? cur.guided.rank_answers : [];
        const critIds = (cur.criteria || []).map((c) => c.id);
        const activeCycles = state.rankCyclesByDec.has(cur.id)
          ? state.rankCyclesByDec.get(cur.id) || []
          : detectPreferenceCycles(critIds, savedRankAnswers);

        if (activeCycles.length > 0) {
          const cycleBox = document.createElement("div");
          cycleBox.className = "cycle-alert";
          cycleBox.setAttribute("role", "status");

          const cHead = document.createElement("div");
          cHead.className = "cycle-alert-head";
          const cEyebrow = document.createElement("span");
          cEyebrow.className = "eyebrow";
          cEyebrow.textContent = "Preference loop detected";
          cHead.append(tbIcon("alert", "sm"), cEyebrow);

          const cMsg = document.createElement("p");
          cMsg.className = "tiny muted";
          cMsg.textContent =
            "These priorities form a cycle, so their inferred order is tied. Flip any pair above to break the loop.";
          cycleBox.append(cHead, cMsg);

          for (const comp of activeCycles) {
            const chain = orderCycleChain(comp, savedRankAnswers);
            const chainEl = document.createElement("div");
            chainEl.className = "cycle-chain";
            chain.forEach((cid, i) => {
              const badge = document.createElement("span");
              badge.className = "badge badge-warm";
              badge.textContent = critById.get(cid)?.name || cid;
              chainEl.append(badge);
              if (i < chain.length - 1) {
                chainEl.append(tbIcon("chevron-right", "sm"));
              }
            });
            cycleBox.append(chainEl);
          }

          slot.append(cycleBox);
        }

        // Resulting order with interactive 1-5 sliders to fine-tune weights directly
        if (qs.length === 0 || rankQuestionsComplete(cur)) {
          appendPrioritySlidersSection(slot, cur, { hasQuestions: qs.length > 0 });
        }
      },
      {
        title: "What matters more?",
        promptLabel: "Find trade-offs",
        promptHint: "Rate options with AI and surface only the priority pairs that conflict.",
        renderOptIn: (slot, cur, runGuide) => {
          const row = document.createElement("div");
          row.className = "rank-top-actions";
          const aiBtn = document.createElement("button");
          aiBtn.type = "button";
          aiBtn.className = "btn btn-ai";
          setLabelWithRobotIcon(aiBtn, "Find trade-offs");
          aiBtn.addEventListener("click", runGuide);
          const pwBtn = document.createElement("button");
          pwBtn.type = "button";
          pwBtn.className = "btn btn-secondary";
          const pwSpan = document.createElement("span");
          pwSpan.textContent = "Pairwise";
          pwBtn.append(pwSpan);
          pwBtn.addEventListener("click", () => openPairwiseDialog(cur));
          row.append(aiBtn, pwBtn);
          slot.append(row);
        },
        renderFallback: (slot, cur) => {
          appendPrioritySlidersSection(slot, cur, { hasQuestions: false });
        },
      },
    ),
  );
}

// Step 5 · Check the calls that decide the lead
export function renderGuidedCheckStep(container, dec, analysis) {
  const activeOpts = (dec.options || []).filter((o) => o.status === "active");
  if ((dec.criteria || []).length === 0 || activeOpts.length < 2) {
    const warn = document.createElement("div");
    warn.className = "card";
    const p = document.createElement("p");
    p.textContent = "This step needs at least 2 options and 1 priority.";
    warn.append(p);
    container.append(warn);
    return;
  }

  renderStandingsCard(container, dec, analysis);

  container.append(
    buildGuideCard(
      dec,
      "check",
      (slot, data, cur) => {
        const qs = data.questions || [];
        const answeredKeys = new Set(cur.guided?.check_answered || []);
        const savedAnswers = cur.guided?.check_answers || {};
        const checkKey = (q) => [q.option_a, q.option_b].sort().join("|") + `|${q.criterion_id}`;
        const local = state.checkAnswers;
        qs.forEach((q, idx) => {
          const key = checkKey(q);
          const pickedVal = local.get(key) || savedAnswers[key] || "";
          const done = Boolean(pickedVal) || answeredKeys.has(key);
          const busy = state.checkInFlight.has(key);
          const block = document.createElement("div");
          block.className = `guide-forced${done ? " answered" : ""}`;
          const count = document.createElement("span");
          count.className = "eyebrow";
          count.textContent = `${idx + 1} of ${qs.length}${done ? " · Done" : ""}`;
          const prompt = document.createElement("p");
          prompt.className = "guide-q-text";
          prompt.textContent = q.prompt;
          const grid = document.createElement("div");
          grid.className = "pairwise-grid";
          for (const [side, oid, title] of [
            ["a", q.option_a, q.option_a_title],
            ["b", q.option_b, q.option_b_title],
          ]) {
            const isSel = pickedVal === oid;
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = `pairwise-choice${isSel ? " selected" : ""}`;
            btn.setAttribute("aria-pressed", String(isSel));
            btn.disabled = busy;
            const name = document.createElement("strong");
            name.textContent = title;
            btn.append(name);
            btn.addEventListener("click", () => answer(side, oid));
            grid.append(btn);
          }
          const isSame = pickedVal === "same";
          const same = document.createElement("button");
          same.type = "button";
          same.className = `btn btn-ghost btn-sm guide-tie${isSame ? " selected" : ""}`;
          same.setAttribute("aria-pressed", String(isSame));
          same.disabled = busy;
          same.textContent = "About the same";
          same.addEventListener("click", () => answer("same", "same"));
          block.append(count, prompt, grid, same);
          slot.append(block);

          async function answer(side, chosenVal) {
            if (state.checkInFlight.has(key)) return;
            const prev = local.get(key);
            state.checkInFlight.add(key);
            local.set(key, chosenVal);
            appHooks.syncStepFooter();
            // Update buttons in-place immediately to avoid double-rendering the whole workbench
            for (const b of block.querySelectorAll("button")) {
              b.disabled = true;
            }
            same.classList.toggle("selected", chosenVal === "same");
            same.setAttribute("aria-pressed", String(chosenVal === "same"));
            let changed = false;
            try {
              const resp = await api(`/api/decisions/${encodeURIComponent(cur.id)}/guided/check`, {
                method: "POST",
                body: { option_a: q.option_a, option_b: q.option_b, criterion_id: q.criterion_id, answer: side },
              });
              if (state.currentDecision?.id === cur.id) {
                const keepStep = state.currentDecision.current_step;
                setCurrentBundle({ ...resp.decision, current_step: keepStep }, resp.analysis);
                changed = true;
              }
            } catch (err) {
              if (prev === undefined) local.delete(key);
              else local.set(key, prev);
              changed = true;
              showToast(err.message || "Could not save that call.");
            } finally {
              state.checkInFlight.delete(key);
              if (changed && state.currentDecision?.id === cur.id) appHooks.renderWorkbench();
            }
          }
        });

        const allDone = qs.length > 0 && qs.every((q) => local.has(checkKey(q)) || answeredKeys.has(checkKey(q)));
        if (allDone) {
          const more = document.createElement("div");
          more.className = "calm-nudge";
          const t = document.createElement("span");
          t.className = "tiny";
          t.textContent = "Standings updated. Check more pairs or continue.";
          const b = document.createElement("button");
          b.type = "button";
          b.className = "btn btn-ai btn-sm";
          setLabelWithRobotIcon(b, "Check the next calls");
          b.addEventListener("click", () => loadGuide(cur, "check", { refresh: true }));
          more.append(t, b);
          slot.append(more);
        }
      },
      {
        title: "A few calls decide this",
        promptLabel: "Find decisive calls",
        promptHint: "Surface the head-to-head option comparisons that actually decide the lead.",
      },
    ),
  );

  const gridDet = document.createElement("details");
  gridDet.className = "tb-disclosure";
  gridDet.open = state.checkGridOpen;
  const gridSum = makeDisclosureSummary("See or adjust every rating");
  const gridBody = document.createElement("div");
  gridBody.className = "disclosure-body";
  gridDet.addEventListener("toggle", () => {
    state.checkGridOpen = gridDet.open;
  });
  if (gridDet.open) renderOneCriterionScorer(gridBody, dec, { quickScale: false, autoDraft: false });
  else
    gridDet.addEventListener(
      "toggle",
      () => {
        if (gridDet.open && !gridBody.childElementCount) renderOneCriterionScorer(gridBody, dec, { quickScale: false, autoDraft: false });
      },
      { once: true },
    );
  gridDet.append(gridSum, gridBody);
  container.append(gridDet);

  renderGutCheckCard(container, dec);
}

// Step 6 · Decide
export function renderGuidedDecideStep(container, dec, analysis) {
  if (dec.status !== "decided" && dec.status !== "archived") {
    container.append(
      buildGuideCard(
        dec,
        "decide",
        (slot, data, cur) => {
          const items = data.considerations || [];
          if (items.length > 0) {
            const existingTexts = new Set(
              (cur.parked || []).map((p) => String(p.text || "").trim().toLowerCase()),
            );
            const list = document.createElement("div");
            list.className = "guide-considerations-list";
            for (const c of items) {
              const kind = PARKED_KIND_META[c.kind] ? c.kind : "worry";
              const meta = PARKED_KIND_META[kind];
              const alreadyParked = existingTexts.has(String(c.text || "").trim().toLowerCase());

              const row = document.createElement("div");
              row.className = "consideration-row";

              const copy = document.createElement("div");
              copy.className = "consideration-copy";
              const badge = document.createElement("span");
              badge.className = `badge ${meta.badgeClass}`;
              const dot = document.createElement("span");
              dot.className = "badge-dot";
              dot.setAttribute("aria-hidden", "true");
              const bTxt = document.createElement("span");
              bTxt.textContent = meta.label;
              badge.append(dot, bTxt);
              const textP = document.createElement("p");
              textP.textContent = c.text;
              copy.append(badge, textP);

              const parkBtn = document.createElement("button");
              parkBtn.type = "button";
              parkBtn.className = alreadyParked ? "btn btn-ghost btn-sm" : "btn btn-secondary btn-sm";
              parkBtn.disabled = alreadyParked;
              if (alreadyParked) {
                const lbl = document.createElement("span");
                lbl.textContent = "Parked";
                parkBtn.append(tbIcon("check", "sm"), lbl);
              } else {
                const lbl = document.createElement("span");
                lbl.textContent = `+ Park as ${meta.label}`;
                parkBtn.append(lbl);
                parkBtn.addEventListener("click", () => {
                  parkBtn.disabled = true;
                  parkThoughtFromGuide(cur, { kind, text: c.text });
                });
              }

              row.append(copy, parkBtn);
              list.append(row);
            }
            slot.append(list);
          }
        },
        {
          title: "Before you commit",
          promptLabel: "Check blind spots",
          promptHint: "Review where this landed and surface any blind spots before committing.",
        },
      ),
    );
  }
  renderCommitStep(container, dec, analysis);
}
