/* Decisions — Workbench, Hash Routing, Navigation, Step Gating & Step 1 Frame */

import {
  commitTransition,
  openSettingsModal,
  prefersReducedMotion,
  preserveViewportState,
  showToast,
  swapPanel,
  tbIcon,
} from "toolbox-ui";
import { openAdvisorWithPrompt } from "../advisor.js";
import { api, draftCommitForDecision, openDecision, refreshDecisions, setCurrentBundle } from "../api.js";
import {
  $,
  makeInput,
  makeTextarea,
  setCountBadge,
  setLabelWithIcon,
  setLabelWithRobotIcon,
} from "../dom.js";
import { openOutcomeDialog, openPairwiseDialog } from "../modals/dialogs.js";
import {
  GUIDED_STEPS,
  guideKey,
  maxStepReached,
  modeLabel,
  REVERSIBILITY_META,
  runtime,
  state,
  stepsForMode,
} from "../state.js";
import { renderCommitStep } from "./commit.js";
import { flushGuidedStep1Saves, hasGuideData, loadGuide, rankQuestionsComplete } from "./guided_core.js";
import {
  renderGuidedCheckStep,
  renderGuidedDecideStep,
  renderGuidedFrameStep,
  renderGuidedOptionsStep,
  renderGuidedPrioritiesStep,
  renderGuidedRankStep,
} from "./guided_steps.js";
import { renderCalibrationTab, renderDecisionsList } from "./list_calibration.js";
import { renderDeepCriteriaStep, renderDeepOptionsStep } from "./options_criteria.js";
import { renderQuickCompareStep } from "./quick_compare.js";
import { renderDeepScoreStep } from "./scoring.js";
import { renderWorriesJarTray, syncWorriesJarHeader } from "./worries_jar.js";

let _lastWorkbenchStepKey = "";
let _saveFrameTimer = null;

// ── URL Hash State ───────────────────────────────────────────────────────────

export function syncUrlHash({ push = true } = {}) {
  const params = new URLSearchParams();
  if (state.activeTab === "journal") {
    params.set("tab", "journal");
  } else if (state.activeTab === "work" && state.currentDecision) {
    params.set("id", state.currentDecision.id);
    if (state.currentDecision.current_step) {
      params.set("step", String(state.currentDecision.current_step));
    }
  }
  const qs = params.toString();
  const nextHash = qs ? `#${qs}` : "";
  const nextUrl = `${window.location.pathname}${nextHash}`;
  const currentUrl = `${window.location.pathname}${window.location.hash}`;
  if (currentUrl !== nextUrl) {
    if (push) window.history.pushState(null, "", nextUrl);
    else window.history.replaceState(null, "", nextUrl);
  }
}

export async function applyUrlHash({ resetDefaults = false } = {}) {
  const raw = window.location.hash.replace(/^#/, "");
  const params = new URLSearchParams(raw);
  const tab = params.get("tab") || "";
  const decId = params.get("id") || "";
  const checkinId = params.get("checkin") || "";
  const stepParam = parseInt(params.get("step") || "", 10);

  if (tab === "settings") {
    if (!["list", "work", "journal"].includes(state.activeTab)) {
      setActiveTab("list", { skipHash: true });
    }
    openSettingsModal();
    return;
  }
  if (tab === "journal") {
    setActiveTab("journal", { skipHash: true });
    if (checkinId) {
      const match = (state.decisions || []).find((d) => d.id === checkinId);
      if (match) {
        openOutcomeDialog(match);
      } else {
        try {
          const res = await api(`/api/decisions/${encodeURIComponent(checkinId)}`);
          if (res?.decision) openOutcomeDialog(res.decision);
        } catch {
          // Ignore stale or unknown checkin deep-link cleanly
        }
      }
    }
    return;
  }
  if (decId) {
    if (!state.currentDecision || state.currentDecision.id !== decId) {
      await openDecision(decId, { skipHash: true, overrideStep: Number.isFinite(stepParam) ? stepParam : null });
    } else if (Number.isFinite(stepParam) && stepParam !== state.currentDecision.current_step) {
      const reached = maxStepReached(state.currentDecision);
      await goToStep(Math.min(stepParam, reached), { skipHash: true, triggerAi: false });
    }
    return;
  }
  if (resetDefaults || tab === "list" || tab === "work" || !state.currentDecision) {
    state.currentDecision = null;
    state.currentAnalysis = null;
    setActiveTab("list", { skipHash: true });
  }
}

// ── Navigation Switching (Desktop Topbar Switch + Mobile Bottom Nav) ─────────

export function setActiveTab(tabKey, { skipHash = false, closeDecision = false } = {}) {
  if (tabKey === "settings") {
    openSettingsModal();
    return;
  }
  if (closeDecision) {
    state.currentDecision = null;
    state.currentAnalysis = null;
    syncWorriesJarHeader(null);
  }
  let safeKey = ["work", "list", "journal"].includes(tabKey) ? tabKey : "list";
  if (safeKey === "work" && !state.currentDecision) {
    safeKey = "list";
  }
  state.activeTab = safeKey;

  // Primary section highlight: active decision belongs under Decisions ("list")
  const primarySection = safeKey === "journal" ? "journal" : "list";
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".nav-switch-btn"))) {
    const isPressed = btn.dataset.tab === primarySection;
    btn.setAttribute("aria-pressed", String(isPressed));
  }
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".mobile-nav-btn"))) {
    const isCurrent = btn.dataset.tab === primarySection;
    btn.classList.toggle("active", isCurrent);
    if (isCurrent) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  }

  const stepBarWrap = $("step-bar-wrap");
  if (stepBarWrap) {
    stepBarWrap.hidden = !(safeKey === "work" && Boolean(state.currentDecision));
  }

  const mainPane = /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
  swapPanel(mainPane, () => {
    ["list", "work", "journal"].forEach((k) => {
      const panel = $(`tab-${k}`);
      if (panel) panel.hidden = k !== safeKey;
    });
  });
  if (safeKey === "list") renderDecisionsList();
  if (safeKey === "journal") renderCalibrationTab();
  if (!skipHash) syncUrlHash();
}

export function updateTabBadges() {
  const activeCount = state.decisions.filter((d) => d.status === "active").length;
  const dueCount = state.calibration?.counts?.revisit_due || 0;
  for (const id of ["nav-badge-active", "mobile-badge-active"]) {
    const el = $(id);
    if (!el) continue;
    setCountBadge(el, activeCount);
    el.hidden = activeCount === 0;
  }
  for (const id of ["nav-badge-due", "mobile-badge-due"]) {
    const el = $(id);
    if (!el) continue;
    setCountBadge(el, dueCount);
    el.hidden = dueCount === 0;
  }
}

// ── Step Navigation & AI Trigger Prediction ──────────────────────────────────

export function needsPairwiseCheck(dec) {
  return Boolean(
    dec &&
      dec.mode === "deep" &&
      dec.status === "active" &&
      (dec.criteria || []).length >= 2 &&
      !dec.pairwise_completed_at,
  );
}

export function willNextStepTriggerAi(dec, curStep) {
  if (!dec || dec.mode !== "guided" || dec.status !== "active") return false;
  const nextStep = Number(curStep) + 1;
  if (nextStep < 2 || nextStep > GUIDED_STEPS.length) return false;
  const nextKey = GUIDED_STEPS[nextStep - 1]?.key || "";
  if (!nextKey) return false;
  const activeOpts = (dec.options || []).filter((o) => o.status === "active");
  const crits = dec.criteria || [];
  if (nextKey === "rank" && (activeOpts.length < 2 || crits.length < 2)) return false;
  if (nextKey === "check" && (activeOpts.length < 2 || crits.length === 0)) return false;
  const reached = maxStepReached(dec);
  return nextStep > reached || !hasGuideData(dec, nextKey);
}

export async function advanceToNextStep() {
  const dec = state.currentDecision;
  if (!dec) return;
  const curStep = Number(dec.current_step) || 1;
  const triggerAi = willNextStepTriggerAi(dec, curStep);
  await goToStep(curStep + 1, { triggerAi });
}

export async function goToStep(
  stepNum,
  { skipHash = false, bypassPairwiseGuard = false, triggerAi = false } = {},
) {
  const dec = state.currentDecision;
  if (!dec) return;
  const steps = stepsForMode(dec.mode);
  const maxStep = steps.length;
  const reached = maxStepReached(dec);
  const target = Math.max(1, Math.min(maxStep, stepNum));

  // Step rail navigation cannot jump past steps that have not yet been reached
  if (!triggerAi && target > reached + 1) return;

  // Flush any pending debounced Step 1 edits before moving on so Step 2 sees the latest context
  if (dec.mode === "guided" && Number(dec.current_step) === 1 && target !== 1) {
    await flushGuidedStep1Saves(dec);
  }
  if (dec.mode === "guided" && Number(dec.current_step) === 4 && target !== 4 && runtime.pendingRankSave) {
    await runtime.pendingRankSave;
  }

  // Guided: the Rank step's forced choices set the priority order, so ask before moving past it
  if (
    dec.mode === "guided" &&
    dec.status === "active" &&
    Number(dec.current_step) === 4 &&
    target > 4
  ) {
    if (state.guideLoading.has(guideKey(dec.id, "rank"))) {
      showToast("Still finding the trade-offs — give it a moment.");
      return;
    }
    if (!rankQuestionsComplete(dec)) {
      showToast("Pick a side for each comparison (or “About equal”) — that sets your priority order.");
      return;
    }
  }

  // Force Pairwise Priority Check before advancing past Step 3 in Deep mode
  if (!bypassPairwiseGuard && target >= 4 && needsPairwiseCheck(dec)) {
    openPairwiseDialog(dec, { advanceToStep: target });
    return;
  }

  dec.current_step = target;
  if (!dec.guided || typeof dec.guided !== "object") dec.guided = {};
  dec.guided.max_step_reached = Math.max(reached, target);
  renderWorkbench();
  if (!skipHash) syncUrlHash();

  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, {
      method: "PATCH",
      body: { current_step: target },
    });
    if (state.currentDecision?.id === dec.id) {
      setCurrentBundle(data.decision, data.analysis);
    }
  } catch {
    // non-fatal step persistence error
  }

  // Bottom Next button explicitly triggers Guided AI for newly reached / uncached steps
  const latest = state.currentDecision?.id === dec.id ? state.currentDecision : dec;
  if (triggerAi && latest.mode === "guided" && latest.status === "active") {
    const nextKey = steps[target - 1]?.key || "";
    if (nextKey) {
      void loadGuide(latest, nextKey);
      if (
        nextKey === "decide" &&
        (latest.options || []).some((o) => o.status === "active") &&
        !state.commitDraft.decision_reason &&
        !state.commitDraft.first_step &&
        state.draftingCommitFor !== latest.id &&
        !state.autoGenCommitTried.has(latest.id)
      ) {
        void draftCommitForDecision(latest, { silent: true });
      }
    }
  }
}

// ── Active Decision Workbench Renderer ───────────────────────────────────────

export function scrollStepRailToPill(rail, pill, { animate = true } = {}) {
  if (!rail || !pill) return;
  const targetLeft = Math.max(0, pill.offsetLeft - (rail.clientWidth - pill.offsetWidth) / 2);
  const behavior = animate && !prefersReducedMotion() ? "smooth" : "instant";
  if (typeof rail.scrollTo === "function") {
    rail.scrollTo({ left: targetLeft, behavior });
  } else {
    rail.scrollLeft = targetLeft;
  }
}

export function renderWorkbench() {
  const tabWork = $("tab-work");
  const stepBarWrap = $("step-bar-wrap");
  const mainPane = /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
  const dec = state.currentDecision;

  if (!dec) {
    _lastWorkbenchStepKey = "";
    syncWorriesJarHeader(null);
    if (stepBarWrap) stepBarWrap.hidden = true;
    const jarSlot = $("worries-jar-slot");
    if (jarSlot) {
      jarSlot.hidden = true;
      jarSlot.replaceChildren();
    }
    if (state.activeTab === "work") {
      setActiveTab("list", { skipHash: true });
    }
    return;
  }

  const steps = stepsForMode(dec.mode);
  const curStep = Math.max(1, Math.min(steps.length, Number(dec.current_step) || 1));
  const reached = maxStepReached(dec);
  const nextStepKey = `${dec.id}:${dec.mode}:${curStep}`;
  const stepChanged = nextStepKey !== _lastWorkbenchStepKey;
  _lastWorkbenchStepKey = nextStepKey;

  const commitWorkbenchDom = () => {
    preserveViewportState(
      mainPane,
      () => {
        if (stepBarWrap) {
          stepBarWrap.hidden = state.activeTab !== "work";
        }

        const revMeta = REVERSIBILITY_META[dec.reversibility] || REVERSIBILITY_META.two_way;
        const modeBadge = $("dec-mode-badge");
        modeBadge.textContent = modeLabel(dec.mode);
        modeBadge.className = `badge ${dec.mode === "quick" ? "" : "badge-accent"}`;

        const revBadge = $("dec-rev-badge");
        revBadge.textContent = revMeta.label;
        revBadge.className = `badge ${revMeta.badgeClass}`;

        const statusBadge = $("dec-status-badge");
        statusBadge.textContent = dec.status === "decided" ? "Decided" : dec.status === "archived" ? "Archived" : "Active";
        statusBadge.className = `badge ${dec.status === "decided" ? "badge-ok" : ""}`;

        const deadlineEl = $("dec-deadline-meta");
        if (dec.deadline) {
          deadlineEl.textContent = `Due ${dec.deadline}`;
          deadlineEl.hidden = false;
        } else {
          deadlineEl.hidden = true;
        }

        $("dec-title-heading").textContent = dec.title;
        const pinnedEl = $("dec-pinned-question");
        pinnedEl.textContent = dec.core_question && dec.core_question !== dec.title ? dec.core_question : "";
        pinnedEl.hidden = !pinnedEl.textContent;

        $("dec-promote-btn").hidden = dec.mode !== "quick" || dec.status !== "active";

        // Sticky Top Step Bar (completed/seen steps navigate freely without firing AI; unseen steps are dimmed placeholders)
        const rail = $("step-rail");
        const prevRailScrollLeft = rail.scrollLeft;
        rail.replaceChildren();
        let currentStepBtn = null;
        for (const s of steps) {
          const isCurrent = s.num === curStep;
          const isDone = s.num < curStep;
          const isFuture = s.num > reached;

          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = `tab-btn step-tab${isCurrent ? " active" : ""}${isDone ? " done" : ""}${isFuture ? " future" : ""}`;
          if (isCurrent) {
            btn.setAttribute("aria-current", "step");
            currentStepBtn = btn;
          }
          if (isFuture) {
            btn.disabled = true;
            btn.title = "Use Next at the bottom to advance to this step";
          }
          const numSpan = document.createElement("span");
          numSpan.className = "step-num";
          if (isDone) {
            numSpan.replaceChildren(tbIcon("check", "sm"));
          } else {
            numSpan.textContent = String(s.num);
          }
          const lblSpan = document.createElement("span");
          lblSpan.textContent = s.title;
          btn.append(numSpan, lblSpan);
          if (!isFuture) {
            btn.addEventListener("click", () => goToStep(s.num, { triggerAi: false }));
          }
          rail.append(btn);
        }
        if (stepChanged && currentStepBtn) {
          window.requestAnimationFrame(() => {
            scrollStepRailToPill(rail, currentStepBtn, { animate: true });
          });
        } else {
          rail.scrollLeft = prevRailScrollLeft;
        }

        // Inline Worries Jar Parking Lot Tray
        renderWorriesJarTray($("worries-jar-slot"), dec);

        // Render active step content (ONE step at a time)
        const surface = $("step-surface");
        surface.replaceChildren();
        runtime.guideSlotRefresh = null;
        if (dec.mode === "guided") {
          const key = steps[curStep - 1].key;
          if (key === "frame") renderGuidedFrameStep(surface, dec);
          else if (key === "options") renderGuidedOptionsStep(surface, dec);
          else if (key === "priorities") renderGuidedPrioritiesStep(surface, dec);
          else if (key === "rank") renderGuidedRankStep(surface, dec);
          else if (key === "check") renderGuidedCheckStep(surface, dec, state.currentAnalysis);
          else renderGuidedDecideStep(surface, dec, state.currentAnalysis);
        } else if (curStep === 1) {
          renderStepFrame(surface, dec);
        } else if (dec.mode === "quick" && curStep === 2) {
          renderQuickCompareStep(surface, dec, state.currentAnalysis);
        } else if (dec.mode === "quick" && curStep === 3) {
          renderCommitStep(surface, dec, state.currentAnalysis);
        } else if (dec.mode === "deep" && curStep === 2) {
          renderDeepOptionsStep(surface, dec);
        } else if (dec.mode === "deep" && curStep === 3) {
          renderDeepCriteriaStep(surface, dec);
        } else if (dec.mode === "deep" && curStep === 4) {
          renderDeepScoreStep(surface, dec, state.currentAnalysis);
        } else {
          renderCommitStep(surface, dec, state.currentAnalysis);
        }

        // Step footer navigation (Robot icon whenever Next will invoke AI)
        $("step-prev-btn").hidden = curStep <= 1;
        const nextBtn = $("step-next-btn");
        nextBtn.hidden = curStep >= steps.length;
        if (curStep < steps.length) {
          const nextTriggersAi = willNextStepTriggerAi(dec, curStep);
          const nextLabel =
            dec.mode === "deep" && curStep === 3 && needsPairwiseCheck(dec)
              ? "Rank Priorities (2 at a Time)"
              : `Next: ${steps[curStep].title}`;
          if (nextTriggersAi) {
            const lbl = document.createElement("span");
            lbl.textContent = nextLabel;
            nextBtn.replaceChildren(tbIcon("robot"), lbl, tbIcon("arrow-right"));
            nextBtn.dataset.aiTrigger = "true";
          } else {
            setLabelWithIcon(nextBtn, nextLabel, "arrow-right");
            delete nextBtn.dataset.aiTrigger;
          }
        }
        $("step-progress-label").textContent = `Step ${curStep} of ${steps.length} · ${steps[curStep - 1].title}`;
      },
      { focusContainer: tabWork },
    );
  };

  commitTransition(commitWorkbenchDom, { label: "decisions:workbench" });
}

// ── Step 1: Frame & Context ──────────────────────────────────────────────────

export function renderStepFrame(container, dec) {
  const card = document.createElement("div");
  card.className = "card";

  const head = document.createElement("div");
  head.className = "card-head";
  const headText = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = "Step 1 · Frame";
  headText.append(h3);
  head.append(headText);
  card.append(head);

  const queueSave = (patch) => {
    if (_saveFrameTimer) clearTimeout(_saveFrameTimer);
    _saveFrameTimer = window.setTimeout(async () => {
      try {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, {
          method: "PATCH",
          body: patch,
        });
        setCurrentBundle(data.decision, data.analysis);
        $("dec-title-heading").textContent = data.decision.title;
        const pinnedEl = $("dec-pinned-question");
        pinnedEl.textContent =
          data.decision.core_question && data.decision.core_question !== data.decision.title
            ? data.decision.core_question
            : "";
        pinnedEl.hidden = !pinnedEl.textContent;
        refreshDecisions();
      } catch {
        // silent retry on next edit
      }
    }, 450);
  };

  // 1. Notes & context box (avoid echoing the title back into the box)
  const dumpField = document.createElement("div");
  dumpField.className = "field";
  const dumpLbl = document.createElement("label");
  dumpLbl.textContent = "Notes & context";
  const dumpTa = makeTextarea(
    "Constraints, facts, or initial thoughts...",
    4,
  );
  const initialDump = (dec.brain_dump || "").trim();
  dumpTa.value = initialDump === (dec.title || "").trim() ? "" : dec.brain_dump || "";
  dumpTa.addEventListener("input", () => {
    dec.brain_dump = dumpTa.value;
    queueSave({ brain_dump: dumpTa.value });
  });

  const helpers = document.createElement("div");
  helpers.className = "prompt-helpers";
  for (const [chipLabel, starterText] of [
    ["Appeal", "Appeal: "],
    ["Concerns", "Concerns: "],
    ["If I wait", "If I wait: "],
  ]) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "tb-chip";
    chip.textContent = chipLabel;
    chip.addEventListener("click", () => {
      const prefix = dumpTa.value.trim() ? `${dumpTa.value.trimEnd()}\n` : "";
      dumpTa.value = `${prefix}${starterText}`;
      dec.brain_dump = dumpTa.value;
      queueSave({ brain_dump: dumpTa.value });
      dumpTa.focus();
      dumpTa.setSelectionRange(dumpTa.value.length, dumpTa.value.length);
    });
    helpers.append(chip);
  }
  dumpField.append(dumpLbl, dumpTa, helpers);

  // 2. Optional Adviser assist (on-demand only — Quick & Deep are manual-first)
  const nudge = document.createElement("div");
  nudge.className = "calm-nudge";
  const nudgeTxt = document.createElement("span");
  nudgeTxt.className = "tiny";
  nudgeTxt.textContent = "Draft starter options and priorities from your notes.";
  const nudgeBtns = document.createElement("div");
  nudgeBtns.className = "action-row";

  const untangleBtn = document.createElement("button");
  untangleBtn.type = "button";
  untangleBtn.className = "btn btn-ai btn-sm";
  setLabelWithRobotIcon(untangleBtn, "Draft Board");
  untangleBtn.addEventListener("click", () => {
    openAdvisorWithPrompt(
      "Draft starter lists for this decision right now (3–4 concrete options and 3–5 priorities) using 1-click proposals so I can just keep, edit, or delete them. Do not ask open-ended questions.",
    );
  });

  nudgeBtns.append(untangleBtn);
  nudge.append(nudgeTxt, nudgeBtns);

  card.append(dumpField, nudge);

  // 4. Everything secondary tucked cleanly behind ONE collapsed disclosure (NEVER open by default)
  const extra = document.createElement("details");
  extra.className = "disclosure-card";
  const sum = document.createElement("summary");
  sum.textContent = "Optional details · rename, deadline, boundaries";
  const body = document.createElement("div");
  body.className = "disclosure-body";

  const titleField = document.createElement("div");
  titleField.className = "field";
  const titleLbl = document.createElement("label");
  titleLbl.textContent = "Decision title";
  const titleIn = makeInput("text", "Short recognizable title");
  titleIn.value = dec.title || "";
  titleIn.addEventListener("input", () => {
    dec.title = titleIn.value;
    queueSave({ title: titleIn.value });
  });
  titleField.append(titleLbl, titleIn);

  const qField = document.createElement("div");
  qField.className = "field";
  const qLbl = document.createElement("label");
  qLbl.textContent = "Specific question (optional subtitle)";
  const qIn = makeInput("text", "Specific framing question");
  qIn.value = dec.core_question && dec.core_question !== dec.title ? dec.core_question : "";
  qIn.addEventListener("input", () => {
    dec.core_question = qIn.value;
    queueSave({ core_question: qIn.value });
  });
  qField.append(qLbl, qIn);

  const barField = document.createElement("div");
  barField.className = "field";
  const barLbl = document.createElement("label");
  barLbl.textContent = "Minimum bar";
  const barIn = makeInput("text", "e.g. Workable for one year");
  barIn.value = dec.good_enough_bar || "";
  barIn.addEventListener("input", () => {
    dec.good_enough_bar = barIn.value;
    queueSave({ good_enough_bar: barIn.value });
  });
  barField.append(barLbl, barIn);

  const dlField = document.createElement("div");
  dlField.className = "field";
  const dlLbl = document.createElement("label");
  dlLbl.textContent = "Deadline";
  const dlIn = makeInput("text", "e.g. Application due March 15");
  dlIn.value = dec.deadline || "";
  dlIn.addEventListener("input", () => {
    dec.deadline = dlIn.value;
    queueSave({ deadline: dlIn.value });
  });
  dlField.append(dlLbl, dlIn);

  const oosField = document.createElement("div");
  oosField.className = "field";
  const oosLbl = document.createElement("label");
  oosLbl.textContent = "Not trying to solve right now";
  const oosIn = makeInput("text", "e.g. Long-term 10-year plan");
  oosIn.value = dec.out_of_scope || "";
  oosIn.addEventListener("input", () => {
    dec.out_of_scope = oosIn.value;
    queueSave({ out_of_scope: oosIn.value });
  });
  oosField.append(oosLbl, oosIn);

  body.append(titleField, qField, barField, dlField, oosField);
  extra.append(sum, body);
  card.append(extra);
  container.append(card);
}
