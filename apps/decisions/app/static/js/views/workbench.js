/* Decisions — Workbench, Hash Routing, Navigation, Step Gating & Step 1 Frame */

import {
  commitTransition,
  openSettingsModal,
  prefersReducedMotion,
  preserveViewportState,
  scrollIntoViewSafe,
  showToast,
  swapPanel,
  tbIcon,
} from "toolbox-ui";
import { api, openDecision, patchDecisionQuiet, refreshDecisions, setCurrentBundle } from "../api.js";
import {
  $,
  formatShortDate,
  makeChoiceChip,
  makeDisclosureSummary,
  makeInput,
  makeTextarea,
  setCountBadge,
  setLabelWithIcon,
} from "../dom.js";
import { closeItemEditDialog, openOutcomeDialog } from "../modals/dialogs.js";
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
import { flushCommitSafeguards, renderCommitStep } from "./commit.js";
import {
  busyReasonForDecision,
  checkQuestionsComplete,
  flushGuidedStep1Saves,
  hasGuideData,
  isDecisionBusy,
  loadGuide,
  rankQuestionsComplete,
} from "./guided_core.js";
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
import { renderDeepScoreStep } from "./scoring.js";
import { closeWorriesJarDialog, renderWorriesJarBody } from "./worries_jar.js";

let _lastWorkbenchStepKey = "";
let _saveFrameTimer = null;
/** @type {{ decId: string, patch: Record<string, unknown> } | null} */
let _pendingFrameSave = null;

async function flushFrameStep1Saves(dec) {
  if (_saveFrameTimer) {
    clearTimeout(_saveFrameTimer);
    _saveFrameTimer = null;
  }
  const pending = _pendingFrameSave;
  _pendingFrameSave = null;
  if (!pending || (dec && pending.decId !== dec.id)) return;
  const patch = { ...pending.patch };
  if (Object.keys(patch).length === 0) return;
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(pending.decId)}`, {
      method: "PATCH",
      body: patch,
    });
    if (state.currentDecision?.id === data.decision.id) {
      const keepStep = state.currentDecision.current_step;
      setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
      $("dec-title-heading").textContent = data.decision.title;
    }
    refreshDecisions();
  } catch {
    // silent retry on next edit
  }
}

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
    closeItemEditDialog();
    closeWorriesJarDialog();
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
  const activeCount = state.decisions.filter(
    (d) => d.status === "active" && !state.pendingDeletes.has(d.id) && state.pendingDelete?.decisionId !== d.id,
  ).length;
  const dueCount = (state.calibration?.revisit_due || []).filter(
    (d) => !state.pendingDeletes.has(d.id) && state.pendingDelete?.decisionId !== d.id,
  ).length;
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

export function getNextStepGate(dec, curStep) {
  if (!dec) return { ready: false, busy: false, reason: "" };
  const steps = stepsForMode(dec.mode);
  if (curStep >= steps.length) return { ready: false, busy: false, reason: "" };
  if (isDecisionBusy(dec)) {
    return { ready: false, busy: true, reason: busyReasonForDecision(dec) || "Working…" };
  }
  if (dec.status !== "active") {
    return { ready: true, busy: false, reason: "" };
  }
  const activeOpts = (dec.options || []).filter((o) => o.status === "active");
  const crits = dec.criteria || [];

  if (curStep === 1) {
    if (!String(dec.title || "").trim()) {
      return { ready: false, busy: false, reason: "Enter a decision title to continue." };
    }
    return { ready: true, busy: false, reason: "" };
  }

  if (dec.mode === "guided") {
    const key = steps[curStep - 1]?.key || "";
    if (key === "options") {
      if (activeOpts.length < 2) {
        return { ready: false, busy: false, reason: "Add at least 2 options to continue." };
      }
      return { ready: true, busy: false, reason: "" };
    }
    if (key === "priorities") {
      if (activeOpts.length < 2) {
        return { ready: false, busy: false, reason: "Needs at least 2 options (Step 2)." };
      }
      if (crits.length < 2) {
        return { ready: false, busy: false, reason: "Add at least 2 priorities to continue." };
      }
      return { ready: true, busy: false, reason: "" };
    }
    if (key === "rank") {
      if (activeOpts.length < 2 || crits.length < 2) {
        return { ready: false, busy: false, reason: "Needs at least 2 options and 2 priorities." };
      }
      if (!rankQuestionsComplete(dec)) {
        return { ready: false, busy: false, reason: "Answer each comparison above to continue." };
      }
      return { ready: true, busy: false, reason: "" };
    }
    if (key === "check") {
      if (activeOpts.length < 2 || crits.length === 0) {
        return { ready: false, busy: false, reason: "Needs at least 2 options and 1 priority." };
      }
      if (!checkQuestionsComplete(dec)) {
        return { ready: false, busy: false, reason: "Answer each comparison above to continue." };
      }
      return { ready: true, busy: false, reason: "" };
    }
    return { ready: true, busy: false, reason: "" };
  }

  // Manual mode (5 steps)
  if (curStep === 2 && activeOpts.length < 2) {
    return { ready: false, busy: false, reason: "Add at least 2 options to continue." };
  }
  if (curStep === 3) {
    if (activeOpts.length < 2) {
      return { ready: false, busy: false, reason: "Needs at least 2 options (Step 2)." };
    }
    if (crits.length < 2) {
      return { ready: false, busy: false, reason: "Add at least 2 priorities to continue." };
    }
  }
  if (curStep === 4) {
    if (activeOpts.length < 2 || crits.length === 0) {
      return { ready: false, busy: false, reason: "Needs at least 2 options and 1 priority." };
    }
    if ((dec.scores || []).length === 0) {
      return { ready: false, busy: false, reason: "Rate options on at least one priority to continue." };
    }
  }
  return { ready: true, busy: false, reason: "" };
}

export function syncStepFooter() {
  const dec = state.currentDecision;
  const prevBtn = $("step-prev-btn");
  const nextBtn = $("step-next-btn");
  const progEl = $("step-progress-label");
  const decidedActs = $("step-decided-actions");
  const reopenBtn = /** @type {HTMLButtonElement | null} */ ($("step-reopen-btn"));
  if (!dec || !prevBtn || !nextBtn || !progEl) return;

  const steps = stepsForMode(dec.mode);
  const curStep = Math.max(1, Math.min(steps.length, Number(dec.current_step) || 1));
  const busy = isDecisionBusy(dec);
  const gate = getNextStepGate(dec, curStep);
  const isSealedFinalStep =
    curStep >= steps.length && (dec.status === "decided" || dec.status === "archived");

  prevBtn.hidden = curStep <= 1;
  prevBtn.disabled = busy;
  nextBtn.hidden = curStep >= steps.length;
  if (decidedActs) decidedActs.hidden = !isSealedFinalStep;
  if (reopenBtn) reopenBtn.disabled = busy;

  if (curStep < steps.length) {
    const nextTriggersAi = willNextStepTriggerAi(dec, curStep);
    const nextLabel = `Next: ${steps[curStep].title}`;
    if (nextTriggersAi) {
      const lbl = document.createElement("span");
      lbl.textContent = nextLabel;
      nextBtn.replaceChildren(tbIcon("robot", "md"), lbl, tbIcon("arrow-right"));
      nextBtn.dataset.aiTrigger = "true";
    } else {
      setLabelWithIcon(nextBtn, nextLabel, "arrow-right");
      delete nextBtn.dataset.aiTrigger;
    }
    nextBtn.disabled = !gate.ready;
    nextBtn.title = gate.reason || "";
  }

  progEl.hidden = isSealedFinalStep;
  if (!isSealedFinalStep) {
    if (!gate.ready && !gate.busy && gate.reason && curStep < steps.length) {
      progEl.textContent = gate.reason;
      progEl.dataset.gate = "true";
    } else {
      progEl.textContent = `Step ${curStep} of ${steps.length} · ${steps[curStep - 1].title}`;
      delete progEl.dataset.gate;
    }
  } else {
    delete progEl.dataset.gate;
  }

  // Also keep step-rail buttons inert while an AI or transition call is in flight
  for (const btn of /** @type {NodeListOf<HTMLButtonElement>} */ (
    document.querySelectorAll("#step-rail .step-tab")
  )) {
    const isFuture = btn.classList.contains("future");
    btn.disabled = isFuture || busy;
  }
}

export async function advanceToNextStep() {
  const dec = state.currentDecision;
  if (!dec) return;
  const curStep = Number(dec.current_step) || 1;
  const gate = getNextStepGate(dec, curStep);
  if (!gate.ready) {
    if (gate.reason) showToast(gate.reason, { tone: "warm" });
    syncStepFooter();
    return;
  }
  const triggerAi = willNextStepTriggerAi(dec, curStep);
  await goToStep(curStep + 1, { triggerAi });
}

export async function goToStep(
  stepNum,
  { skipHash = false, triggerAi = false } = {},
) {
  const dec = state.currentDecision;
  if (!dec) return;
  if (isDecisionBusy(dec)) return;
  const steps = stepsForMode(dec.mode);
  const maxStep = steps.length;
  const reached = maxStepReached(dec);
  const target = Math.max(1, Math.min(maxStep, stepNum));
  const curStep = Number(dec.current_step) || 1;

  // Step rail navigation cannot jump past steps that have not yet been reached
  if (!triggerAi && target > reached) {
    // Allow forward progression by 1 step only via Next (which enforces getNextStepGate)
    if (target > curStep + 1) return;
    const gate = getNextStepGate(dec, curStep);
    if (!gate.ready) {
      if (gate.reason) showToast(gate.reason, { tone: "warm" });
      syncStepFooter();
      return;
    }
  }

  state.navigatingStep = true;
  syncStepFooter();

  try {
    // Flush any pending debounced Step 1 edits before moving on so Step 2 sees the latest context
    if (dec.mode === "guided" && curStep === 1 && target !== 1) {
      await flushGuidedStep1Saves(dec);
    } else if (dec.mode !== "guided" && curStep === 1 && target !== 1) {
      await flushFrameStep1Saves(dec);
    }
    if (dec.mode === "guided" && curStep === 4 && target !== 4 && runtime.pendingRankSave) {
      await runtime.pendingRankSave;
    }
    if (curStep === maxStep && target !== maxStep) {
      await flushCommitSafeguards(dec);
    }

    // Guided: the Rank step's forced choices set the priority order, so ask before moving past it
    if (
      dec.mode === "guided" &&
      dec.status === "active" &&
      curStep === 4 &&
      target > 4
    ) {
      if (state.guideLoading.has(guideKey(dec.id, "rank"))) {
        showToast("Still finding the trade-offs — give it a moment.", { tone: "warm" });
        return;
      }
      if (!rankQuestionsComplete(dec)) {
        showToast("Pick a side for each comparison (or “About equal”) — that sets your priority order.", {
          tone: "warm",
        });
        return;
      }
    }

    // Persist step change for active decisions so subsequent AI calls read the latest state with zero race
    if (dec.status === "active") {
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
    }

    const latest = state.currentDecision?.id === dec.id ? state.currentDecision : dec;
    latest.current_step = target;
    if (!latest.guided || typeof latest.guided !== "object") latest.guided = {};
    latest.guided.max_step_reached = Math.max(reached, target);

    // Kick off loadGuide BEFORE renderWorkbench & releasing navigatingStep so the new step
    // paints straight into its loading state and Next never flickers enabled.
    // Step 6 (decide) drafts rationale, next step, safeguards, and blind spots in ONE combined call.
    if (triggerAi && latest.mode === "guided" && latest.status === "active") {
      const nextKey = steps[target - 1]?.key || "";
      if (nextKey) {
        void loadGuide(latest, nextKey);
      }
    }

    renderWorkbench();
    if (!skipHash) syncUrlHash();
  } finally {
    state.navigatingStep = false;
    syncStepFooter();
  }
}

// ── Active Decision Workbench Renderer ───────────────────────────────────────

export function scrollStepRailToPill(rail, pill, { animate = false } = {}) {
  if (!rail || !pill) return;
  const behavior = animate && !prefersReducedMotion() ? "smooth" : "instant";
  if (typeof pill.scrollIntoView === "function") {
    scrollIntoViewSafe(pill, { inline: "center", block: "nearest", behavior });
    return;
  }
  const targetLeft = Math.max(0, (pill.offsetLeft || 0) - ((rail.clientWidth || 0) - (pill.offsetWidth || 0)) / 2);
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
    closeWorriesJarDialog();
    if (stepBarWrap) stepBarWrap.hidden = true;
    const rail = $("step-rail");
    if (rail) {
      rail.dataset.railSig = "";
      rail.replaceChildren();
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
        modeBadge.className = `badge ${dec.mode === "guided" ? "badge-accent" : ""}`;

        const revBadge = $("dec-rev-badge");
        revBadge.textContent = revMeta.label;
        revBadge.className = `badge ${revMeta.badgeClass}`;

        const statusBadge = $("dec-status-badge");
        statusBadge.textContent = dec.status === "decided" ? "Decided" : dec.status === "archived" ? "Archived" : "Active";
        statusBadge.className = `badge ${dec.status === "decided" ? "badge-ok" : ""}`;

        const deadlineEl = $("dec-deadline-meta");
        const formattedDeadline =
          dec.deadline && /^\d{4}-\d{2}-\d{2}/.test(dec.deadline)
            ? formatShortDate(dec.deadline)
            : dec.deadline;
        if (formattedDeadline) {
          deadlineEl.textContent = `Due ${formattedDeadline}`;
          deadlineEl.hidden = false;
        } else {
          deadlineEl.hidden = true;
        }

        $("dec-title-heading").textContent = dec.title;

        const mobileMetaEl = $("dec-mobile-meta");
        if (mobileMetaEl) {
          const metaBits = [
            modeLabel(dec.mode),
            revMeta.label,
            formattedDeadline
              ? `Due ${formattedDeadline}`
              : dec.status === "decided"
                ? "Decided"
                : dec.status === "archived"
                  ? "Archived"
                  : "",
          ].filter(Boolean);
          mobileMetaEl.textContent = metaBits.join(" · ");
          mobileMetaEl.hidden = metaBits.length === 0;
        }

        // Sticky Top Step Bar (only rebuild DOM when decision/mode/step/reached changes so the bar never blinks)
        const rail = $("step-rail");
        const railSig = `${dec.id}:${dec.mode}:${curStep}:${reached}`;
        if (rail.dataset.railSig !== railSig) {
          rail.dataset.railSig = railSig;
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
          if (currentStepBtn) {
            scrollStepRailToPill(rail, currentStepBtn, { animate: false });
            window.requestAnimationFrame(() => {
              scrollStepRailToPill(rail, currentStepBtn, { animate: false });
            });
          } else {
            rail.scrollLeft = prevRailScrollLeft;
          }
        } else if (stepChanged) {
          const activeStepBtn = /** @type {HTMLElement | null} */ (rail.querySelector(".step-tab.active"));
          if (activeStepBtn) {
            scrollStepRailToPill(rail, activeStepBtn, { animate: false });
            window.requestAnimationFrame(() => {
              scrollStepRailToPill(rail, activeStepBtn, { animate: false });
            });
          }
        }

        // Keep Worries Jar header count and open modal body synced
        renderWorriesJarBody(dec);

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
        } else if (curStep === 2) {
          renderDeepOptionsStep(surface, dec);
        } else if (curStep === 3) {
          renderDeepCriteriaStep(surface, dec);
        } else if (curStep === 4) {
          renderDeepScoreStep(surface, dec, state.currentAnalysis);
        } else {
          renderCommitStep(surface, dec, state.currentAnalysis);
        }

        // Step footer navigation (stage completion gate + robot icon whenever Next invokes AI)
        syncStepFooter();
      },
      { focusContainer: tabWork },
    );
  };

  commitTransition(commitWorkbenchDom, { label: "decisions:workbench" });
}

// ── Step 1: Frame & Context (Manual — mirrors Guided Step 1 cleanly) ────────

export function renderStepFrame(container, dec) {
  const card = document.createElement("div");
  card.className = "card";

  const head = document.createElement("div");
  head.className = "card-head";
  const headText = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = "Step 1 · What decision needs to be made?";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent = "State the core decision and any key context.";
  headText.append(h3, sub);
  head.append(headText);
  card.append(head);

  const queueSave = (patch, { immediate = false } = {}) => {
    if (_pendingFrameSave && _pendingFrameSave.decId === dec.id) {
      Object.assign(_pendingFrameSave.patch, patch);
    } else {
      _pendingFrameSave = { decId: dec.id, patch: { ...patch } };
    }
    if (immediate) {
      void flushFrameStep1Saves(dec);
      return;
    }
    if (_saveFrameTimer) clearTimeout(_saveFrameTimer);
    _saveFrameTimer = window.setTimeout(() => {
      void flushFrameStep1Saves(dec);
    }, 450);
  };

  // 1. Editable auto-grow decision title (matches Guided Step 1)
  const qField = document.createElement("div");
  qField.className = "field";
  const qIn = makeTextarea("e.g. Transfer schools this fall?", 1, "guided-question-input tb-autogrow");
  qIn.setAttribute("aria-label", "Decision question");
  qIn.value = dec.title || "";
  qIn.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      qIn.blur();
    }
  });
  qIn.addEventListener("input", () => {
    const val = qIn.value.replace(/[\r\n]+/g, " ").replace(/\s{2,}/g, " ").trim();
    dec.title = val;
    syncStepFooter();
    if (val) queueSave({ title: val });
  });
  qIn.addEventListener("change", () => {
    const val = qIn.value.replace(/[\r\n]+/g, " ").replace(/\s{2,}/g, " ").trim();
    if (val) queueSave({ title: val }, { immediate: true });
  });
  qField.append(qIn);
  card.append(qField);

  // 2. Reversibility chips (matches Guided Step 1)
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
          await flushFrameStep1Saves(dec);
          await patchDecisionQuiet(state.currentDecision || dec, { reversibility: val }, { rerender: true });
        } catch (err) {
          showToast(err.message || "Could not save.", { tone: "danger" });
        }
      }),
    );
  }
  revWrap.append(revLbl, revChips);
  card.append(revWrap);

  // 3. Notes & context (auto-growing textarea)
  const dumpField = document.createElement("div");
  dumpField.className = "field";
  const dumpId = `frame-dump-${dec.id}`;
  const dumpLbl = document.createElement("label");
  dumpLbl.htmlFor = dumpId;
  dumpLbl.textContent = "Notes & context";
  const dumpTa = makeTextarea("Constraints, facts, or initial thoughts...", 3, "tb-autogrow commit-reason-input");
  dumpTa.id = dumpId;
  dumpTa.name = "brain_dump";
  const initialDump = (dec.brain_dump || "").trim();
  dumpTa.value = initialDump === (dec.title || "").trim() ? "" : dec.brain_dump || "";
  dumpTa.addEventListener("input", () => {
    dec.brain_dump = dumpTa.value;
    queueSave({ brain_dump: dumpTa.value });
  });
  dumpTa.addEventListener("change", () => queueSave({ brain_dump: dumpTa.value }, { immediate: true }));
  dumpField.append(dumpLbl, dumpTa);
  card.append(dumpField);

  // 4. Optional framing boundaries tucked behind one clean .tb-disclosure
  const extra = document.createElement("details");
  extra.className = "tb-disclosure";
  extra.open = Boolean((dec.good_enough_bar || "").trim() || (dec.deadline || "").trim() || (dec.out_of_scope || "").trim());
  const sum = makeDisclosureSummary("Optional details", "deadline, boundaries");
  const body = document.createElement("div");
  body.className = "disclosure-body";

  const barField = document.createElement("div");
  barField.className = "field";
  const barId = `frame-good-enough-${dec.id}`;
  const barLbl = document.createElement("label");
  barLbl.htmlFor = barId;
  barLbl.textContent = "Minimum bar";
  const barIn = makeInput("text", "e.g. Workable for one year");
  barIn.id = barId;
  barIn.name = "good_enough_bar";
  barIn.value = dec.good_enough_bar || "";
  barIn.addEventListener("input", () => {
    dec.good_enough_bar = barIn.value;
    queueSave({ good_enough_bar: barIn.value });
  });
  barIn.addEventListener("change", () => queueSave({ good_enough_bar: barIn.value }, { immediate: true }));
  barField.append(barLbl, barIn);

  const dlField = document.createElement("div");
  dlField.className = "field";
  const dlId = `frame-deadline-${dec.id}`;
  const dlLbl = document.createElement("label");
  dlLbl.htmlFor = dlId;
  dlLbl.textContent = "Deadline";
  const dlIn = makeInput("text", "e.g. March 15");
  dlIn.id = dlId;
  dlIn.name = "deadline";
  dlIn.value = dec.deadline || "";
  dlIn.addEventListener("input", () => {
    dec.deadline = dlIn.value;
    queueSave({ deadline: dlIn.value });
  });
  dlIn.addEventListener("change", () => queueSave({ deadline: dlIn.value }, { immediate: true }));
  dlField.append(dlLbl, dlIn);

  const oosField = document.createElement("div");
  oosField.className = "field";
  const oosId = `frame-out-of-scope-${dec.id}`;
  const oosLbl = document.createElement("label");
  oosLbl.htmlFor = oosId;
  oosLbl.textContent = "Not trying to solve right now";
  const oosIn = makeInput("text", "e.g. Long-term 10-year plan");
  oosIn.id = oosId;
  oosIn.name = "out_of_scope";
  oosIn.value = dec.out_of_scope || "";
  oosIn.addEventListener("input", () => {
    dec.out_of_scope = oosIn.value;
    queueSave({ out_of_scope: oosIn.value });
  });
  oosIn.addEventListener("change", () => queueSave({ out_of_scope: oosIn.value }, { immediate: true }));
  oosField.append(oosLbl, oosIn);

  body.append(barField, dlField, oosField);
  extra.append(sum, body);
  card.append(extra);
  container.append(card);
}
