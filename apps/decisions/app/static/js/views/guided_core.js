/* Decisions — Guided Mode Core: Cache, Fingerprints, Guide Card & Save Coordination */

import { ariaNotify, showToast } from "toolbox-ui";
import { api, setCurrentBundle } from "../api.js";
import { setLabelWithRobotIcon } from "../dom.js";
import { appHooks, currentGuidedStepKey, guideKey, runtime, state } from "../state.js";

// Upstream-input signature per step so returning after editing an earlier step auto-refreshes,
// while editing inside the current step never spams Gemini on every keystroke or click.
export function clientGuideSig(dec, step) {
  if (!dec) return "";
  if (step === "frame") return dec.id;
  const framePart = JSON.stringify([
    dec.title || "",
    dec.core_question || "",
    dec.brain_dump || "",
    dec.reversibility || "",
    dec.deadline || "",
    dec.good_enough_bar || "",
    dec.out_of_scope || "",
    Object.entries(dec.guided?.frame_answers || {}).sort(),
  ]);
  const parkedPart = JSON.stringify(
    (dec.parked || [])
      .filter((p) => !p.resolved)
      .map((p) => [p.id, p.kind || "worry", p.text || ""])
      .sort((a, b) => a[0].localeCompare(b[0])),
  );
  if (step === "options") return `${framePart}|${parkedPart}`;
  const optsPart = JSON.stringify(
    (dec.options || [])
      .map((o) => [o.id, o.title, o.summary || "", o.pros || [], o.cons || [], o.status])
      .sort((a, b) => a[0].localeCompare(b[0])),
  );
  if (step === "priorities") return `${framePart}|${parkedPart}|${optsPart}`;
  const critsPart = JSON.stringify(
    (dec.criteria || [])
      .map((c) => [c.id, c.name, c.description || "", Boolean(c.is_dealbreaker)])
      .sort((a, b) => a[0].localeCompare(b[0])),
  );
  const scoresPart = JSON.stringify(
    (dec.scores || [])
      .map((s) => `${s.option_id}|${s.criterion_id}|${s.score}|${s.dealbreaker_failed ? 1 : 0}`)
      .sort(),
  );
  if (step === "rank") return `${framePart}|${optsPart}|${critsPart}|${scoresPart}`;
  const weightsPart = JSON.stringify(
    (dec.criteria || []).map((c) => [c.id, Number(c.weight)]).sort((a, b) => a[0].localeCompare(b[0])),
  );
  if (step === "check") return `${framePart}|${optsPart}|${critsPart}|${weightsPart}`;
  const gutPart = JSON.stringify(
    (dec.options || []).map((o) => [o.id, o.gut_reaction || ""]).sort((a, b) => a[0].localeCompare(b[0])),
  );
  return `${framePart}|${optsPart}|${critsPart}|${weightsPart}|${scoresPart}|${gutPart}`;
}

function extractPersistedGuideData(dec, step) {
  const note = dec?.guided?.notes?.[step];
  if (!note || typeof note !== "object") return undefined;
  if (note.data && typeof note.data === "object") return note.data;
  if (typeof note.summary === "string" && note.summary.trim()) {
    return { observation: note.summary.trim() };
  }
  return undefined;
}

export function getGuideData(decOrId, step) {
  const decId = typeof decOrId === "string" ? decOrId : decOrId?.id || "";
  if (!decId) return undefined;
  const entry = state.guideCache.get(guideKey(decId, step));
  if (entry?.data) return entry.data;
  const dec = typeof decOrId === "object" && decOrId ? decOrId : state.currentDecision?.id === decId ? state.currentDecision : null;
  return extractPersistedGuideData(dec, step);
}

export function hasGuideData(dec, step) {
  return Boolean(getGuideData(dec, step));
}

export function trackStep1Save(promise) {
  runtime.pendingStep1Saves.add(promise);
  promise.finally(() => runtime.pendingStep1Saves.delete(promise));
  return promise;
}

export async function flushGuidedStep1Saves(dec) {
  const patch = {};
  if (runtime.guidedSaveTimer) {
    clearTimeout(runtime.guidedSaveTimer);
    runtime.guidedSaveTimer = null;
    if (runtime.guidedPendingTitle && runtime.guidedPendingTitle.decId === dec.id && runtime.guidedPendingTitle.val) {
      patch.title = runtime.guidedPendingTitle.val;
    }
    runtime.guidedPendingTitle = null;
  }
  if (runtime.guidedFieldTimers.size > 0) {
    for (const [fieldName, entry] of runtime.guidedFieldTimers.entries()) {
      clearTimeout(entry.timer);
      if (entry.decId === dec.id) {
        patch[fieldName] = entry.val;
      }
    }
    runtime.guidedFieldTimers.clear();
  }
  if (runtime.frameNoteTimers.size > 0) {
    const flushedAnswers = {};
    for (const [q, entry] of runtime.frameNoteTimers.entries()) {
      clearTimeout(entry.timer);
      if (entry.decId === dec.id) flushedAnswers[q] = entry.val;
    }
    runtime.frameNoteTimers.clear();
    if (Object.keys(flushedAnswers).length > 0) {
      trackStep1Save(
        api(`/api/decisions/${encodeURIComponent(dec.id)}/guided/frame`, {
          method: "POST",
          body: { answers: flushedAnswers },
        })
          .then((data) => {
            if (state.currentDecision?.id === dec.id) {
              const keepStep = state.currentDecision.current_step;
              setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
            }
          })
          .catch(() => {}),
      );
    }
  }
  if (Object.keys(patch).length > 0) {
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, { method: "PATCH", body: patch });
      if (state.currentDecision?.id === dec.id) setCurrentBundle(data.decision, data.analysis);
    } catch {
      // non-fatal
    }
  }
  if (runtime.pendingStep1Saves.size > 0) {
    await Promise.allSettled(runtime.pendingStep1Saves);
  }
}

export function isDecisionBusy(dec) {
  if (!dec) return false;
  if (state.navigatingStep) return true;
  const prefix = `${dec.id}:`;
  for (const k of state.guideLoading) {
    if (k.startsWith(prefix)) return true;
  }
  return Boolean(
    state.generatingOptionsFor === dec.id ||
      state.refiningOptionFor === dec.id ||
      Boolean(state.refiningOptionId) ||
      state.generatingPrioritiesFor === dec.id ||
      state.refiningPriorityFor === dec.id ||
      state.generatingScoresFor === dec.id ||
      state.draftingCommitFor === dec.id ||
      state.checkInFlight.size > 0 ||
      runtime.pendingRankSave,
  );
}

export function busyReasonForDecision(dec) {
  if (!dec) return "";
  for (const [stepKey, label] of [
    ["frame", "Framing decision…"],
    ["options", "Drafting options…"],
    ["priorities", "Drafting priorities…"],
    ["rank", "Finding priority trade-offs…"],
    ["check", "Finding decisive calls…"],
    ["decide", "Reviewing before commit…"],
  ]) {
    if (state.guideLoading.has(guideKey(dec.id, stepKey))) return label;
  }
  if (state.generatingOptionsFor === dec.id) return "Drafting options…";
  if (state.refiningOptionFor === dec.id || state.refiningOptionId) return "Refining option…";
  if (state.generatingPrioritiesFor === dec.id) return "Drafting priorities…";
  if (state.refiningPriorityFor === dec.id) return "Refining priority…";
  if (state.generatingScoresFor === dec.id) return "Drafting scores…";
  if (state.draftingCommitFor === dec.id) return "Drafting summary…";
  if (runtime.pendingRankSave) return "Saving priority order…";
  if (state.checkInFlight.size > 0) return "Saving comparison…";
  if (state.navigatingStep) return "Loading step…";
  return "";
}

// Frame/Options/Priorities only repaint the guide card so typing elsewhere isn't interrupted,
// unless the call itself drafted new options/priorities onto the board.
export function refreshGuideOrWorkbench(decId, step, { forceFull = false } = {}) {
  if (state.currentDecision?.id !== decId || currentGuidedStepKey(state.currentDecision) !== step) return;
  const lightweight = !forceFull && (step === "frame" || step === "options" || step === "priorities");
  if (lightweight && runtime.guideSlotRefresh && runtime.guideSlotEl?.isConnected) {
    runtime.guideSlotRefresh();
    appHooks.syncStepFooter();
  } else {
    appHooks.renderWorkbench();
  }
}

export async function loadGuide(dec, step, { refresh = false } = {}) {
  if (!dec) return;
  const key = guideKey(dec.id, step);
  if (state.guideLoading.has(key)) return;
  const prevOptCount = (dec.options || []).length;
  const prevCritCount = (dec.criteria || []).length;
  let boardGrew = false;
  state.guideLoading.add(key);
  state.guideErrors.delete(key);
  refreshGuideOrWorkbench(dec.id, step);
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/guide`, {
      method: "POST",
      body: { step, refresh },
    });
    const nextDec = data.decision || dec;
    boardGrew = (nextDec.options || []).length !== prevOptCount || (nextDec.criteria || []).length !== prevCritCount;
    const sig = clientGuideSig(nextDec, step);
    state.guideCache.set(key, { sig, data: data.guide || {} });
    // Only apply the returned bundle if the user is still viewing this exact decision & step
    // (never yank the user back to an earlier step if they already navigated forward).
    if (state.currentDecision?.id === dec.id && currentGuidedStepKey(state.currentDecision) === step) {
      const keepStep = state.currentDecision.current_step;
      setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
    }
  } catch (err) {
    state.guideErrors.set(key, err.message || "The guide could not load.");
  } finally {
    state.guideLoading.delete(key);
    if (state.currentDecision?.id === dec.id && currentGuidedStepKey(state.currentDecision) === step) {
      refreshGuideOrWorkbench(dec.id, step, { forceFull: boardGrew });
    }
  }
}

export function guideLoadingText(step, dec) {
  if (step === "options") {
    return (dec?.options || []).length === 0
      ? "Drafting starter options from your question & answers…"
      : "Looking over your options for gaps or new angles…";
  }
  if (step === "priorities") {
    return (dec?.criteria || []).length === 0
      ? "Drafting priorities that separate your options…"
      : "Looking over your priorities for missing angles…";
  }
  return (
    {
      frame: "Reading your question…",
      rank: "Rating options and identifying priority trade-offs…",
      check: "Finding the few ratings that decide the result…",
      decide: "Reviewing where this landed and drafting your safeguards & summary…",
    }[step] || "Thinking…"
  );
}

export function buildGuideCard(
  dec,
  step,
  renderBody,
  {
    title = "",
    refreshLabel = "",
    promptLabel = "",
    promptHint = "",
    renderOptIn = null,
    renderFallback = null,
  } = {},
) {
  const card = document.createElement("div");
  card.className = "card guide-card";
  card.setAttribute("aria-live", "polite");
  runtime.guideSlotEl = card;

  const paint = () => {
    card.replaceChildren();
    const key = guideKey(dec.id, step);
    const loading = state.guideLoading.has(key);
    const err = state.guideErrors.get(key);
    const cur = state.currentDecision && state.currentDecision.id === dec.id ? state.currentDecision : dec;
    const data = getGuideData(cur, step);

    const head = document.createElement("div");
    head.className = "guide-head";
    const eyebrow = document.createElement("span");
    eyebrow.className = "eyebrow";
    eyebrow.textContent = title || "Guide";
    head.append(eyebrow);

    const hasCustomOptIn = typeof renderOptIn === "function";
    if (data) {
      const again = document.createElement("button");
      again.type = "button";
      again.className = "btn btn-ai btn-sm";
      if (loading) {
        setLabelWithRobotIcon(again, "Looking…");
      } else {
        setLabelWithRobotIcon(again, refreshLabel || "Look again");
      }
      again.disabled = loading;
      again.addEventListener("click", () => loadGuide(cur, step, { refresh: true }));
      head.append(again);
    } else if (err && !loading) {
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "btn btn-ai btn-sm";
      setLabelWithRobotIcon(retry, "Try again");
      retry.addEventListener("click", () => loadGuide(cur, step, { refresh: true }));
      head.append(retry);
    } else if (!loading && !hasCustomOptIn) {
      const runBtn = document.createElement("button");
      runBtn.type = "button";
      runBtn.className = "btn btn-ai btn-sm";
      setLabelWithRobotIcon(runBtn, promptLabel || "Run Guide");
      runBtn.addEventListener("click", () => loadGuide(cur, step, { refresh: true }));
      head.append(runBtn);
    }
    card.append(head);

    if (loading && !data) {
      const p = document.createElement("div");
      p.className = "guide-loading muted";
      p.setAttribute("aria-busy", "true");
      const sp = document.createElement("progress");
      sp.className = "tb-spinner tb-spinner-sm";
      sp.setAttribute("aria-label", "Loading guide");
      const txt = document.createElement("span");
      txt.textContent = guideLoadingText(step, cur);
      p.append(sp, txt);
      card.append(p);
      return;
    }
    if (err && !data) {
      const p = document.createElement("p");
      p.className = "guide-hint muted";
      p.textContent = err;
      card.append(p);
      if (typeof renderFallback === "function") renderFallback(card, cur);
      return;
    }
    if (!data) {
      if (hasCustomOptIn) {
        renderOptIn(card, cur, () => loadGuide(cur, step, { refresh: true }));
      } else if (promptHint) {
        const hint = document.createElement("p");
        hint.className = "guide-hint muted";
        hint.textContent = promptHint;
        card.append(hint);
      }
      if (typeof renderFallback === "function") renderFallback(card, cur);
      return;
    }
    if (data.observation) {
      const note = document.createElement("p");
      note.className = "guide-note";
      note.textContent = data.observation;
      card.append(note);
    }
    renderBody(card, data, cur);
  };

  runtime.guideSlotRefresh = paint;
  paint();
  return card;
}

export async function saveFrameAnswer(dec, question, answer, { refresh = true } = {}) {
  return trackStep1Save(
    (async () => {
      try {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/guided/frame`, {
          method: "POST",
          body: { answers: { [question]: answer } },
        });
        if (state.currentDecision?.id === dec.id) {
          // Preserve current_step if user already moved on while this request was in flight
          const keepStep = state.currentDecision.current_step;
          setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
          if (refresh && currentGuidedStepKey(state.currentDecision) === "frame" && runtime.guideSlotRefresh) {
            runtime.guideSlotRefresh();
          }
        }
      } catch (err) {
        showToast(err.message || "Could not save that answer.");
      }
    })(),
  );
}

export function buildSuggestionRow(dec, why, title, detail, kind) {
  const row = document.createElement("div");
  row.className = "guide-suggestion";
  const txt = document.createElement("div");
  const whyEl = document.createElement("p");
  whyEl.className = "guide-why";
  whyEl.textContent = why || "Have you considered:";
  const tEl = document.createElement("strong");
  tEl.textContent = title;
  txt.append(whyEl, tEl);
  if (detail) {
    const d = document.createElement("p");
    d.className = "muted tiny";
    d.textContent = detail;
    txt.append(d);
  }
  const add = document.createElement("button");
  add.type = "button";
  add.className = "btn btn-secondary btn-sm";
  add.textContent = kind === "option" ? "+ Add option" : "+ Add priority";
  add.addEventListener("click", async () => {
    add.disabled = true;
    try {
      const path = kind === "option" ? "options" : "criteria";
      const body = kind === "option" ? { title, summary: detail || "" } : { name: title, description: detail || "", weight: 3 };
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/${path}`, { method: "POST", body });
      setCurrentBundle(data.decision, data.analysis);
      appHooks.renderWorkbench();
    } catch (err) {
      add.disabled = false;
      showToast(err.message || "Could not add it.");
    }
  });
  row.append(txt, add);
  return row;
}

export function rankPairKey(a, b) {
  return [a, b].sort().join("|");
}

export function rankAnswersFor(dec) {
  if (!state.rankDraft.has(dec.id)) {
    const m = new Map();
    for (const ans of dec.guided?.rank_answers || []) m.set(rankPairKey(ans.a, ans.b), ans.winner);
    state.rankDraft.set(dec.id, m);
  }
  return state.rankDraft.get(dec.id);
}

export function rankQuestionsComplete(dec) {
  if (state.guideLoading.has(guideKey(dec.id, "rank"))) return false;
  if (runtime.pendingRankSave) return false;
  const data = getGuideData(dec, "rank");
  if (!data) return true;
  const qs = data.questions || [];
  const applied = new Set((dec.guided?.rank_answers || []).map((a) => rankPairKey(a.a, a.b)));
  return qs.every((q) => applied.has(rankPairKey(q.a_id, q.b_id)));
}

export function checkQuestionsComplete(dec) {
  if (state.guideLoading.has(guideKey(dec.id, "check"))) return false;
  if (state.checkInFlight.size > 0) return false;
  const data = getGuideData(dec, "check");
  if (!data) return true;
  const qs = data.questions || [];
  if (qs.length === 0) return true;
  const answeredKeys = new Set(dec.guided?.check_answered || []);
  const savedAnswers = dec.guided?.check_answers || {};
  return qs.every((q) => {
    const key = [q.option_a, q.option_b].sort().join("|") + `|${q.criterion_id}`;
    return state.checkAnswers.has(key) || Boolean(savedAnswers[key]) || answeredKeys.has(key);
  });
}

export async function applyGuidedRank(dec, questions) {
  const answers = rankAnswersFor(dec);
  const payload = questions
    .filter((q) => answers.has(rankPairKey(q.a_id, q.b_id)))
    .map((q) => ({ a: q.a_id, b: q.b_id, winner: answers.get(rankPairKey(q.a_id, q.b_id)) }));
  const run = (async () => {
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/guided/rank`, {
        method: "POST",
        body: { answers: payload },
      });
      const cycles = Array.isArray(data.intransitive_cycles) ? data.intransitive_cycles : [];
      state.rankCyclesByDec.set(dec.id, cycles);
      if (state.currentDecision?.id === dec.id) {
        const keepStep = state.currentDecision.current_step;
        setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
        if (currentGuidedStepKey(state.currentDecision) === "rank") appHooks.renderWorkbench();
      }
      ariaNotify(
        data.has_intransitive_cycle || cycles.length > 0
          ? "Preference loop detected in your priority choices."
          : "Priority order updated from your choices.",
      );
    } catch (err) {
      showToast(err.message || "Could not apply your choices.");
    } finally {
      if (runtime.pendingRankSave === run) runtime.pendingRankSave = null;
    }
  })();
  runtime.pendingRankSave = run;
  return run;
}
