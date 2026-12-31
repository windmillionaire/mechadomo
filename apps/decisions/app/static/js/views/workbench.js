/* Decisions — Workbench, Hash Routing, Tabs, Start/Templates & Step 1 Frame */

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
import { openAdvisorWithPrompt, renderAdvisorQuickChips } from "../advisor.js";
import { api, openDecision, refreshDecisions, setCurrentBundle } from "../api.js";
import {
  $,
  makeInput,
  makeTextarea,
  setCountBadge,
  setLabelWithIcon,
  setLabelWithRobotIcon,
} from "../dom.js";
import { openOutcomeDialog, openPairwiseDialog } from "../modals/dialogs.js";
import { guideKey, modeLabel, REVERSIBILITY_META, runtime, state, stepsForMode } from "../state.js";
import { renderCommitStep } from "./commit.js";
import { flushGuidedStep1Saves, rankQuestionsComplete } from "./guided_core.js";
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
import { renderDecisionPrintSheet } from "./print_record.js";
import { renderQuickCompareStep } from "./quick_compare.js";
import { renderDeepScoreStep } from "./scoring.js";
import { renderWorriesJarTray, syncWorriesJarHeader } from "./worries_jar.js";

let _lastWorkbenchStepKey = "";
let _saveFrameTimer = null;

// ── URL Hash State ───────────────────────────────────────────────────────────

export function syncUrlHash({ push = true } = {}) {
  const params = new URLSearchParams();
  if (state.activeTab && state.activeTab !== "work") params.set("tab", state.activeTab);
  if (state.currentDecision) {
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
  const tab = params.get("tab") || (resetDefaults ? "work" : state.activeTab);
  const decId = params.get("id") || "";
  const checkinId = params.get("checkin") || "";
  const stepParam = parseInt(params.get("step") || "", 10);

  if (tab === "settings") {
    if (!["work", "list", "journal"].includes(state.activeTab)) {
      setActiveTab("work", { skipHash: true });
    }
    openSettingsModal();
    return;
  }
  if (["work", "list", "journal"].includes(tab)) {
    setActiveTab(tab, { skipHash: true });
  }
  if (tab === "journal" && checkinId) {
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
    return;
  }
  if (decId) {
    if (!state.currentDecision || state.currentDecision.id !== decId) {
      await openDecision(decId, { skipHash: true, overrideStep: Number.isFinite(stepParam) ? stepParam : null });
    } else if (Number.isFinite(stepParam) && stepParam !== state.currentDecision.current_step) {
      await goToStep(stepParam, { skipHash: true });
    }
  } else if (resetDefaults && state.currentDecision) {
    state.currentDecision = null;
    state.currentAnalysis = null;
    renderWorkbench();
  }
}

// ── Tab Switching ────────────────────────────────────────────────────────────

export function setActiveTab(tabKey, { skipHash = false } = {}) {
  if (tabKey === "settings") {
    openSettingsModal();
    return;
  }
  const safeKey = ["work", "list", "journal"].includes(tabKey) ? tabKey : "work";
  state.activeTab = safeKey;
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".tab-btn"))) {
    const isActive = btn.dataset.tab === safeKey;
    btn.classList.toggle("active", isActive);
    btn.setAttribute("aria-selected", String(isActive));
    if (isActive) {
      scrollIntoViewSafe(btn, { inline: "center", block: "nearest", behavior: "smooth" });
    }
  }
  const mainPane = /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
  swapPanel(mainPane, () => {
    ["work", "list", "journal"].forEach((k) => {
      $(`tab-${k}`).hidden = k !== safeKey;
    });
  });
  if (safeKey === "list") renderDecisionsList();
  if (safeKey === "journal") renderCalibrationTab();
  if (!skipHash) syncUrlHash();
}

export function updateTabBadges() {
  const activeCount = state.decisions.filter((d) => d.status === "active").length;
  const dueCount = state.calibration?.counts?.revisit_due || 0;
  const activeBadge = $("tab-badge-active");
  setCountBadge(activeBadge, activeCount);
  activeBadge.hidden = activeCount === 0;
  const dueBadge = $("tab-badge-due");
  setCountBadge(dueBadge, dueCount);
  dueBadge.hidden = dueCount === 0;
}

// ── Step Navigation ──────────────────────────────────────────────────────────

export function needsPairwiseCheck(dec) {
  return Boolean(
    dec &&
      dec.mode === "deep" &&
      dec.status === "active" &&
      (dec.criteria || []).length >= 2 &&
      !dec.pairwise_completed_at,
  );
}

export async function goToStep(stepNum, { skipHash = false, bypassPairwiseGuard = false } = {}) {
  const dec = state.currentDecision;
  if (!dec) return;
  const maxStep = stepsForMode(dec.mode).length;
  const target = Math.max(1, Math.min(maxStep, stepNum));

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
  renderWorkbench();
  if (!skipHash) syncUrlHash();
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, {
      method: "PATCH",
      body: { current_step: target },
    });
    setCurrentBundle(data.decision, data.analysis);
  } catch {
    // non-fatal step persistence error
  }
}

// ── Start View & Templates ───────────────────────────────────────────────────

export function renderStartResumeStrip() {
  const strip = $("resume-strip");
  const list = $("resume-list");
  list.replaceChildren();
  const active = state.decisions.filter((d) => d.status === "active").slice(0, 3);
  strip.hidden = active.length === 0;
  for (const d of active) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "resume-chip";
    const title = document.createElement("span");
    title.className = "resume-chip-title";
    title.textContent = d.title;
    const meta = document.createElement("span");
    meta.className = "muted tiny";
    const totalSteps = stepsForMode(d.mode).length;
    meta.textContent = `${modeLabel(d.mode)} · Step ${d.current_step}/${totalSteps} · ${d.option_count} options`;
    btn.append(title, meta);
    btn.addEventListener("click", () => openDecision(d.id));
    list.append(btn);
  }
}

export function renderTemplatesGrid() {
  const grid = $("templates-grid");
  grid.replaceChildren();
  for (const tpl of state.templates) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "template-card";
    const head = document.createElement("div");
    head.className = "template-card-head";
    const title = document.createElement("span");
    title.className = "template-card-title";
    title.textContent = tpl.name;
    const badge = document.createElement("span");
    const tplMode = state.startMode === "guided" ? "guided" : tpl.mode;
    badge.className = `badge ${tplMode === "quick" ? "" : "badge-accent"}`;
    badge.textContent = modeLabel(tplMode);
    head.append(title, badge);
    const desc = document.createElement("p");
    desc.className = "muted tiny";
    desc.textContent = tpl.tagline;
    btn.append(head, desc);
    btn.addEventListener("click", async () => {
      try {
        const dump = $("start-dump").value.trim();
        const data = await api("/api/decisions", {
          method: "POST",
          body: {
            title: dump && dump.length <= 120 && !dump.includes("\n") ? dump : tpl.name,
            mode: state.startMode === "guided" ? "guided" : tpl.mode,
            template_key: tpl.key,
            reversibility: tpl.reversibility,
            brain_dump: dump && (dump.length > 120 || dump.includes("\n")) ? dump : "",
          },
        });
        $("start-dump").value = "";
        setCurrentBundle(data.decision, data.analysis);
        await refreshDecisions();
        renderWorkbench();
        renderAdvisorQuickChips();
        syncUrlHash();
      } catch (err) {
        showToast(err.message || "Could not start template.");
      }
    });
    grid.append(btn);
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
  const startView = $("work-start-view");
  const activeView = $("work-active-view");
  const tabWork = $("tab-work");
  const mainPane = /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
  const dec = state.currentDecision;

  if (!dec) {
    _lastWorkbenchStepKey = "";
    syncWorriesJarHeader(null);
    const jarSlot = $("worries-jar-slot");
    if (jarSlot) {
      jarSlot.hidden = true;
      jarSlot.replaceChildren();
    }
    const printSlot = $("decision-print-sheet");
    if (printSlot) printSlot.replaceChildren();
    swapPanel(tabWork, () => {
      startView.hidden = false;
      activeView.hidden = true;
    });
    renderStartResumeStrip();
    return;
  }

  const wasStartVisible = !startView.hidden;
  const steps = stepsForMode(dec.mode);
  const curStep = Math.max(1, Math.min(steps.length, Number(dec.current_step) || 1));
  const nextStepKey = `${dec.id}:${dec.mode}:${curStep}`;
  const stepChanged = nextStepKey !== _lastWorkbenchStepKey;
  _lastWorkbenchStepKey = nextStepKey;

  const commitWorkbenchDom = () => {
    preserveViewportState(
      mainPane,
      () => {
        if (wasStartVisible) {
          swapPanel(tabWork, () => {
            startView.hidden = true;
            activeView.hidden = false;
          });
        } else {
          startView.hidden = true;
          activeView.hidden = false;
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
          deadlineEl.textContent = `Deadline: ${dec.deadline}`;
          deadlineEl.hidden = false;
        } else {
          deadlineEl.hidden = true;
        }

        $("dec-title-heading").textContent = dec.title;
        const pinnedEl = $("dec-pinned-question");
        pinnedEl.textContent = dec.core_question && dec.core_question !== dec.title ? dec.core_question : "";
        pinnedEl.hidden = !pinnedEl.textContent;

        $("dec-promote-btn").hidden = dec.mode !== "quick" || dec.status !== "active";
        const shareBtn = $("dec-share-btn");
        if (shareBtn) shareBtn.hidden = !state.capabilities?.share_enabled;

        // Step rail (preserve horizontal scroll; only scroll horizontally when the active step changed)
        const rail = $("step-rail");
        const prevRailScrollLeft = rail.scrollLeft;
        rail.replaceChildren();
        let currentStepBtn = null;
        for (const s of steps) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = `step-pill${s.num === curStep ? " current" : s.num < curStep ? " done" : ""}`;
          if (s.num === curStep) {
            btn.setAttribute("aria-current", "step");
            currentStepBtn = btn;
          }
          const numSpan = document.createElement("span");
          numSpan.className = "step-num";
          if (s.num < curStep) {
            numSpan.replaceChildren(tbIcon("check", "sm"));
          } else {
            numSpan.textContent = String(s.num);
          }
          const lblSpan = document.createElement("span");
          lblSpan.textContent = s.title;
          btn.append(numSpan, lblSpan);
          btn.addEventListener("click", () => goToStep(s.num));
          rail.append(btn);
        }
        if (stepChanged && currentStepBtn) {
          window.requestAnimationFrame(() => {
            scrollStepRailToPill(rail, currentStepBtn, { animate: !wasStartVisible });
          });
        } else {
          rail.scrollLeft = prevRailScrollLeft;
        }

        // Inline Worries Jar Parking Lot Tray & 1-Page Print Sheet
        renderWorriesJarTray($("worries-jar-slot"), dec);
        renderDecisionPrintSheet($("decision-print-sheet"), dec, state.currentAnalysis);

        // Render active step content (ONE step at a time!)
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

        // Step footer navigation
        $("step-prev-btn").hidden = curStep <= 1;
        const nextBtn = $("step-next-btn");
        nextBtn.hidden = curStep >= steps.length;
        const nextLabel =
          dec.mode === "guided" && curStep < steps.length
            ? `Next: ${steps[curStep].title}`
            : dec.mode === "deep" && curStep === 3 && needsPairwiseCheck(dec)
              ? "Rank Priorities (2 at a Time)"
              : "Next Step";
        setLabelWithIcon(nextBtn, nextLabel, "arrow-right");
        $("step-progress-label").textContent = `Step ${curStep} of ${steps.length} · ${steps[curStep - 1].title}`;
      },
      { focusContainer: tabWork },
    );
  };

  commitTransition(commitWorkbenchDom, { label: "decisions:workbench" });
}

// ── Step 1: Unload & Frame (Calm, Minimal, Anti-Paralysis) ───────────────────

export function renderStepFrame(container, dec) {
  const card = document.createElement("div");
  card.className = "card";

  const head = document.createElement("div");
  head.className = "card-head";
  const headText = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = "Step 1 · Unload Your Head";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent = "Optional notes or context before listing options.";
  headText.append(h3, sub);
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

  // 1. Calm single brain dump box (avoid echoing the title back into the box!)
  const dumpField = document.createElement("div");
  dumpField.className = "field";
  const dumpLbl = document.createElement("label");
  dumpLbl.textContent = "What's swirling in your head about this?";
  const dumpTa = makeTextarea(
    "Constraints, context, or initial thoughts...",
    4,
  );
  const initialDump = (dec.brain_dump || "").trim();
  dumpTa.value = initialDump === (dec.title || "").trim() ? "" : dec.brain_dump || "";
  dumpTa.addEventListener("input", () => {
    dec.brain_dump = dumpTa.value;
    queueSave({ brain_dump: dumpTa.value });
  });

  // Gentle clickable thought-starter chips so a blank box isn't intimidating
  const helpers = document.createElement("div");
  helpers.className = "prompt-helpers";
  for (const [chipLabel, starterText] of [
    ["+ What pulls me toward it", "What pulls me toward this: "],
    ["+ What holds me back", "What holds me back or scares me: "],
    ["+ What happens if I wait", "If I wait / do nothing for now: "],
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
  barLbl.textContent = "What would feel 'good enough'?";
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
