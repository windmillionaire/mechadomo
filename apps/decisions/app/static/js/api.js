/* Decisions — API Client, Bundle Management & AI Generator Helpers */

import { getTimezoneHeaders, showToast } from "toolbox-ui";
import { $ } from "./dom.js";
import { appHooks, currentGuidedStepKey, maxStepReached, runtime, state, stepsForMode } from "./state.js";

export async function api(path, opts = {}) {
  const headers = {
    ...getTimezoneHeaders(),
    ...opts.headers,
  };
  let body = opts.body;
  if (body && typeof body === "object" && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  } else if (typeof body === "string" && !headers["Content-Type"] && !headers["content-type"]) {
    headers["Content-Type"] = "application/json";
  }
  const resp = await fetch(path, {
    method: opts.method || "GET",
    headers,
    body,
    credentials: "same-origin",
    keepalive: Boolean(opts.keepalive),
    signal: opts.signal,
  });
  if (resp.status === 401 && !opts.allowUnauth) {
    appHooks.showAuthGate();
    throw new Error("Sign in required.");
  }
  const text = await resp.text();
  let data = {};
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { detail: text };
    }
  }
  if (!resp.ok) {
    let msg = data.error || `Request failed (${resp.status})`;
    if (typeof data.detail === "string" && data.detail) {
      msg = data.detail;
    } else if (Array.isArray(data.detail) && data.detail.length) {
      msg = data.detail.map((item) => item?.msg || JSON.stringify(item)).join("; ");
    }
    throw new Error(msg);
  }
  return data;
}

export function setCurrentBundle(decision, analysis) {
  const sameDecision = state.currentDecision?.id === decision.id;
  const savedSig = (decision.criteria || []).map((c) => `${c.id}:${Number(c.weight) || 3}`).join(",");
  if (!sameDecision) {
    state.navigatingStep = false;
    state.refiningOptionFor = "";
    state.refiningOptionId = "";
    state.refiningPriorityFor = "";
    state.editingOptionId = "";
    state.addingNoteFor = null;
    state.editingCriterionId = "";
    state.checkGridOpen = false;
    state.commitChosenManually = false;
    state.commitDraftedForOptionId = "";
    state.criterionClarify.clear();
    state.worriesJarOpen = false;
    state.worriesJarFilter = "open";
    state.worriesJarKind = "worry";
    state.standingsHighlightCriterionId = "";
    state.whatIfOpen = false;
    state.whatIfWeights = null;
    state.whatIfSavedSig = savedSig;
    for (const entry of runtime.gutNoteTimers.values()) clearTimeout(entry.timer);
    runtime.gutNoteTimers.clear();
    runtime.gutOptEpochs.clear();
  } else if (state.whatIfSavedSig !== savedSig) {
    state.whatIfWeights = null;
    state.whatIfSavedSig = savedSig;
    if (
      state.standingsHighlightCriterionId &&
      !(decision.criteria || []).some((c) => c.id === state.standingsHighlightCriterionId)
    ) {
      state.standingsHighlightCriterionId = "";
    }
  }
  runtime.gutCheckEpoch += 1;
  state.currentDecision = decision;
  state.currentAnalysis = analysis;
  const activeOpts = (decision.options || []).filter((o) => o.status === "active");
  const prevDraft = sameDecision && decision.status === "active" ? state.commitDraft : null;
  const prevChosenValid =
    state.commitChosenManually && prevDraft?.chosen_option_id && activeOpts.some((o) => o.id === prevDraft.chosen_option_id);
  const defaultChosen =
    decision.chosen_option_id ||
    (prevChosenValid ? prevDraft.chosen_option_id : "") ||
    analysis?.leader_id ||
    (activeOpts[0] ? activeOpts[0].id : "");
  const decideNote = decision.guided?.notes?.decide?.data;
  const noteMatchesChoice =
    Boolean(decideNote) &&
    (!decideNote.drafted_for_option_id || decideNote.drafted_for_option_id === defaultChosen);
  if (decideNote?.decision_reason && !state.commitDraftedForOptionId) {
    state.commitDraftedForOptionId = decideNote.drafted_for_option_id || defaultChosen;
  }
  state.commitDraft = {
    chosen_option_id: defaultChosen,
    decision_reason:
      decision.decision_reason ||
      prevDraft?.decision_reason ||
      (noteMatchesChoice ? decideNote?.decision_reason : "") ||
      "",
    first_step:
      decision.first_step ||
      prevDraft?.first_step ||
      (noteMatchesChoice ? decideNote?.first_step : "") ||
      "",
    pivot_trigger:
      decision.pivot_trigger ||
      prevDraft?.pivot_trigger ||
      (noteMatchesChoice ? decideNote?.pivot_trigger : "") ||
      "",
    confidence: decision.confidence || prevDraft?.confidence || 4,
    revisit_date: decision.revisit_date || prevDraft?.revisit_date || "",
  };
  const critCount = (decision.criteria || []).length;
  if (state.scoreFocusIndex >= critCount) {
    state.scoreFocusIndex = Math.max(0, critCount - 1);
  }
}

export async function patchDecisionQuiet(dec, patch, { rerender = false } = {}) {
  const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, { method: "PATCH", body: patch });
  if (state.currentDecision?.id === dec.id) {
    const keepStep = state.currentDecision.current_step;
    setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
    $("dec-title-heading").textContent = data.decision.title;
    if (rerender) appHooks.renderWorkbench();
    else if (currentGuidedStepKey(state.currentDecision) === "frame" && runtime.guideSlotRefresh) {
      runtime.guideSlotRefresh();
    }
  }
  return data;
}

export async function refreshDecisions() {
  const data = await api("/api/decisions");
  state.decisions = data.decisions || [];
  state.calibration = data.calibration || null;
  appHooks.updateTabBadges();
  if (state.activeTab === "list") appHooks.renderDecisionsList();
  if (state.activeTab === "journal") appHooks.renderCalibrationTab();
}

export async function openDecision(decisionId, { skipHash = false, overrideStep = null } = {}) {
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(decisionId)}`);
    setCurrentBundle(data.decision, data.analysis);
    const maxStep = stepsForMode(state.currentDecision.mode).length;
    if (overrideStep !== null) {
      const reached = maxStepReached(state.currentDecision);
      state.currentDecision.current_step = Math.max(1, Math.min(maxStep, reached, overrideStep));
    } else if (state.currentDecision.status === "decided" || state.currentDecision.status === "archived") {
      state.currentDecision.current_step = maxStep;
    }
    appHooks.setActiveTab("work", { skipHash: true });
    appHooks.renderWorkbench();
    appHooks.renderAdvisorQuickChips();
    if (!skipHash) appHooks.syncUrlHash();
  } catch (err) {
    showToast(err.message || "Could not load decision.");
  }
}

export async function generateOptionsForDecision(dec, { count = 4, silent = false } = {}) {
  if (!dec || state.generatingOptionsFor === dec.id) return;
  state.generatingOptionsFor = dec.id;
  state.autoGenOptionsTried.add(dec.id);
  appHooks.renderWorkbench();
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/generate`, {
      method: "POST",
      body: { count },
    });
    if (state.currentDecision?.id === dec.id) {
      setCurrentBundle(data.decision, data.analysis);
    }
    if (!silent && (data.generated || []).length > 0) {
      showToast(`Drafted ${data.generated.length} starter options — keep, edit, or delete any.`);
    }
  } catch (err) {
    if (!silent) showToast(err.message || "Could not draft options.");
  } finally {
    if (state.generatingOptionsFor === dec.id) {
      state.generatingOptionsFor = "";
    }
    appHooks.renderWorkbench();
  }
}

export async function refineAndAddOption(dec, rawText) {
  const clean = String(rawText || "").trim();
  if (!dec || !clean || state.refiningOptionFor === dec.id) return false;
  state.refiningOptionFor = dec.id;
  appHooks.syncStepFooter();
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/refine`, {
      method: "POST",
      body: { text: clean },
    });
    if (state.currentDecision?.id === dec.id) {
      const keepStep = state.currentDecision.current_step;
      setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
    }
    return true;
  } catch (err) {
    showToast(err.message || "Could not refine option.");
    return false;
  } finally {
    if (state.refiningOptionFor === dec.id) {
      state.refiningOptionFor = "";
    }
    appHooks.renderWorkbench();
  }
}

export async function refineExistingOption(dec, optionId) {
  if (!dec || !optionId || state.refiningOptionId === optionId) return;
  state.refiningOptionId = optionId;
  appHooks.renderWorkbench();
  try {
    const data = await api(
      `/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(optionId)}/refine`,
      { method: "POST" },
    );
    if (state.currentDecision?.id === dec.id) {
      const keepStep = state.currentDecision.current_step;
      setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
    }
  } catch (err) {
    showToast(err.message || "Could not refine option.");
  } finally {
    if (state.refiningOptionId === optionId) {
      state.refiningOptionId = "";
    }
    appHooks.renderWorkbench();
  }
}

export async function refineAndAddPriority(dec, rawText) {
  const clean = String(rawText || "").trim();
  if (!dec || !clean || state.refiningPriorityFor === dec.id) return false;
  state.refiningPriorityFor = dec.id;
  appHooks.renderWorkbench();
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria/refine`, {
      method: "POST",
      body: { text: clean },
    });
    if (state.currentDecision?.id === dec.id) {
      const keepStep = state.currentDecision.current_step;
      setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
    }
    return true;
  } catch (err) {
    showToast(err.message || "Could not refine priority.");
    return false;
  } finally {
    if (state.refiningPriorityFor === dec.id) {
      state.refiningPriorityFor = "";
    }
    appHooks.renderWorkbench();
  }
}

export async function generatePrioritiesForDecision(dec, { count = 5, silent = false } = {}) {
  if (!dec || state.generatingPrioritiesFor === dec.id) return;
  state.generatingPrioritiesFor = dec.id;
  state.autoGenPrioritiesTried.add(dec.id);
  appHooks.renderWorkbench();
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria/generate`, {
      method: "POST",
      body: { count },
    });
    if (state.currentDecision?.id === dec.id) {
      setCurrentBundle(data.decision, data.analysis);
    }
    if (!silent && (data.generated || []).length > 0) {
      showToast(`Added ${data.generated.length} tailored priorities — keep, edit, or delete any.`);
    }
  } catch (err) {
    if (!silent) showToast(err.message || "Could not generate priorities.");
  } finally {
    if (state.generatingPrioritiesFor === dec.id) {
      state.generatingPrioritiesFor = "";
    }
    appHooks.renderWorkbench();
  }
}

export async function generateScoresForDecision(dec, { onlyMissing = false, missingSig = "", silent = false } = {}) {
  if (!dec || state.generatingScoresFor === dec.id) return;
  state.generatingScoresFor = dec.id;
  if (missingSig) state.autoGenScoresTried.add(missingSig);
  appHooks.renderWorkbench();
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/scores/generate`, {
      method: "POST",
      body: { only_missing: onlyMissing },
    });
    if (state.currentDecision?.id === dec.id) {
      setCurrentBundle(data.decision, data.analysis);
    }
    if (!silent && (data.applied || 0) > 0) {
      showToast(
        onlyMissing
          ? `Filled ${data.applied} missing ratings — tap any that feel off to adjust.`
          : "Drafted starting scores — tap any rating that feels off to adjust it.",
      );
    }
  } catch (err) {
    if (!silent) showToast(err.message || "Could not draft starting scores.");
  } finally {
    if (state.generatingScoresFor === dec.id) {
      state.generatingScoresFor = "";
    }
    appHooks.renderWorkbench();
  }
}

export async function draftCommitForDecision(dec, { silent = false } = {}) {
  if (!dec || state.draftingCommitFor === dec.id) return;
  state.draftingCommitFor = dec.id;
  state.autoGenCommitTried.add(dec.id);
  appHooks.renderWorkbench();
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/commit/draft`, {
      method: "POST",
      body: { chosen_option_id: state.commitDraft.chosen_option_id || "" },
    });
    if (state.currentDecision?.id === dec.id && data.draft) {
      state.commitDraft.decision_reason = data.draft.decision_reason || state.commitDraft.decision_reason;
      state.commitDraft.first_step = data.draft.first_step || state.commitDraft.first_step;
      state.commitDraft.pivot_trigger = data.draft.pivot_trigger || state.commitDraft.pivot_trigger;
      state.commitDraftedForOptionId = state.commitDraft.chosen_option_id || "";
    }
    if (!silent) {
      showToast("Drafted rationale and next step — edit anything you like.");
    }
  } catch (err) {
    if (!silent) showToast(err.message || "Could not draft closing summary.");
  } finally {
    if (state.draftingCommitFor === dec.id) {
      state.draftingCommitFor = "";
    }
    appHooks.renderWorkbench();
  }
}

export async function clarifyCriterionForDecision(dec, criterionId) {
  if (!dec || !criterionId) return;
  const existing = state.criterionClarify.get(criterionId);
  if (existing?.loading) return;
  state.criterionClarify.set(criterionId, {
    loading: true,
    data: existing?.data || null,
    error: "",
    answers: existing?.answers || {},
  });
  appHooks.renderWorkbench();
  try {
    const resp = await api(
      `/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(criterionId)}/clarify`,
      { method: "POST" },
    );
    const cur = state.criterionClarify.get(criterionId);
    if (cur) {
      state.criterionClarify.set(criterionId, {
        loading: false,
        data: resp.clarify || {},
        error: "",
        answers: cur.answers || {},
      });
    }
  } catch (err) {
    const cur = state.criterionClarify.get(criterionId);
    if (cur) {
      state.criterionClarify.set(criterionId, {
        loading: false,
        data: null,
        error: err.message || "Could not load quick check-in.",
        answers: cur.answers || {},
      });
    }
  } finally {
    if (state.currentDecision?.id === dec.id) appHooks.renderWorkbench();
  }
}
