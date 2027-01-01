/* Schedule — Tab 3: Guided 4-Step Planning Flow */

import { ariaNotify, disableAutofill, showToast, tbIcon } from "toolbox-ui";
import { apiFetch } from "../api.js";
import {
  $,
  addDaysIso,
  applyCapacityBar,
  formatDayLabel,
  formatMins,
  formatShortDay,
  renderAttachmentPreview,
  setButtonLoading,
  validateUploadFile,
} from "../dom.js";
import { SLOT_LABELS, TIER_LABELS, appHooks, loadBoard, state } from "../state.js";

export function clearPlanDumpFile() {
  if (state.plan.dumpFileUrl) {
    URL.revokeObjectURL(state.plan.dumpFileUrl);
    state.plan.dumpFileUrl = "";
  }
  state.plan.dumpFile = null;
  const input = $("plan-dump-file");
  if (input) input.value = "";
  renderAttachmentPreview($("plan-dump-preview"), null, "", clearPlanDumpFile);
}

export function setPlanDumpFile(file) {
  const check = validateUploadFile(file);
  if (!check.ok) {
    showToast(check.error, { tone: "danger" });
    return false;
  }
  if (state.plan.dumpFileUrl) {
    URL.revokeObjectURL(state.plan.dumpFileUrl);
    state.plan.dumpFileUrl = "";
  }
  state.plan.dumpFile = file;
  if (String(file.type || "").toLowerCase().startsWith("image/")) {
    state.plan.dumpFileUrl = URL.createObjectURL(file);
  }
  renderAttachmentPreview($("plan-dump-preview"), file, state.plan.dumpFileUrl, clearPlanDumpFile);
  return true;
}

export async function initOrResumePlan({ forceNew = false } = {}) {
  if (forceNew) clearPlanDumpFile();
  try {
    if (!forceNew) {
      const res = await apiFetch("/api/plan/active");
      if (res.session) {
        hydratePlanFromSession(res.session);
        renderPlanView();
        return;
      }
    }
    const created = await apiFetch("/api/plan/sessions", {
      method: "POST",
      body: { horizon_start: state.today, horizon_days: 3 },
    });
    hydratePlanFromSession(created.session);
    renderPlanView();
  } catch (err) {
    showToast(err.message || "Could not open guided planner.", { tone: "danger" });
  }
}

export function hydratePlanFromSession(session) {
  const st = session.state || {};
  state.plan.sessionId = session.id;
  state.plan.step = session.current_step || 1;
  state.plan.horizonStart = session.horizon_start || state.today;
  state.plan.horizonDays = session.horizon_days || 3;
  state.plan.brainDump = session.brain_dump || "";
  state.plan.dayOverrides = st.day_overrides || {};
  state.plan.tasks = Array.isArray(st.tasks) ? st.tasks : [];
  state.plan.dayHints = Array.isArray(st.day_hints) ? st.day_hints : [];
  state.plan.analysis = st.analysis || null;
  state.plan.realityNote = st.reality_note || null;
  state.plan.draft = st.draft || null;
  state.plan.planNote = st.plan_note || "";
}

export function planHorizonDates() {
  const start = state.plan.horizonStart || state.today;
  const count = Math.max(1, Math.min(7, Number(state.plan.horizonDays) || 3));
  const out = [];
  for (let i = 0; i < count; i += 1) {
    out.push(addDaysIso(start, i));
  }
  return out;
}

/**
 * Resolve routine default open minutes (before buffer) for a date when no explicit override applies.
 * @param {string} dateIso
 * @returns {number}
 */
export function defaultPlanDayRawMins(dateIso) {
  const boardDay = state.days.find((d) => d.date === dateIso);
  if (boardDay && !boardDay.capacity?.is_override) {
    return Math.max(0, Number(boardDay.capacity.raw_mins) || 0);
  }
  const parts = String(dateIso || "").split("-").map(Number);
  if (parts.length === 3 && parts[0] && parts[1] && parts[2]) {
    const jsWd = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2])).getUTCDay();
    const pyWd = (jsWd + 6) % 7;
    const wdVal = state.activePreset?.weekday_mins?.[String(pyWd)];
    if (wdVal !== undefined && wdVal !== null) {
      return Math.max(0, Number(wdVal) || 0);
    }
  }
  return Math.max(0, Number(state.profile?.default_daily_mins ?? 240));
}

export function effectivePlanDayRawMins(dateIso) {
  const ov = state.plan.dayOverrides[dateIso];
  if (ov && ov.available_mins !== undefined && ov.available_mins !== null) {
    return Math.max(0, Number(ov.available_mins) || 0);
  }
  const boardDay = state.days.find((d) => d.date === dateIso);
  if (boardDay) return Math.max(0, Number(boardDay.capacity.raw_mins) || 0);
  return defaultPlanDayRawMins(dateIso);
}

export function effectivePlanDayEnergy(dateIso) {
  const ov = state.plan.dayOverrides[dateIso];
  if (ov && ov.energy) return String(ov.energy);
  const boardDay = state.days.find((d) => d.date === dateIso);
  return String(boardDay?.capacity?.energy || "normal");
}

export function isPlanDayMinsOverride(dateIso) {
  const ov = state.plan.dayOverrides[dateIso];
  if (ov && ov.available_mins !== undefined && ov.available_mins !== null) {
    return true;
  }
  const boardDay = state.days.find((d) => d.date === dateIso);
  return Boolean(boardDay?.capacity?.is_override);
}

/**
 * Mirror `app/planner.py:compute_day_capacity()` including light (0.75x) and high (1.15x)
 * energy pace multipliers when open minutes are not explicitly overridden.
 * @param {string} dateIso
 * @returns {number}
 */
export function effectivePlanDayUsableMins(dateIso) {
  const raw = effectivePlanDayRawMins(dateIso);
  if (raw <= 0) return 0;
  const isOverride = isPlanDayMinsOverride(dateIso);
  const energy = effectivePlanDayEnergy(dateIso);
  const rawBuf = state.activePreset?.buffer_pct ?? state.profile?.buffer_pct ?? 20;
  const buf = Math.max(0, Math.min(50, Number(rawBuf) || 0));
  let effectiveRaw = raw;
  if (!isOverride && energy === "light") {
    effectiveRaw = Math.max(30, Math.round(raw * 0.75));
  } else if (!isOverride && energy === "high") {
    effectiveRaw = Math.min(600, Math.round(raw * 1.15));
  }
  return Math.max(15, Math.round((effectiveRaw * (100 - buf)) / 100));
}

function existingAnchorsForDate(dateIso, dayOverrides, boardDays) {
  const ov = dayOverrides?.[dateIso];
  if (ov && Array.isArray(ov.anchors)) return [...ov.anchors];
  const boardDay = (boardDays || []).find((d) => d.date === dateIso);
  return Array.isArray(boardDay?.setting?.anchors) ? [...boardDay.setting.anchors] : [];
}

/**
 * Check whether a parsed `day_hints` item is currently applied to `dayOverrides`.
 * @param {{ date?: string, anchor?: string, suggested_energy?: string }} hint
 * @param {Record<string, any>} dayOverrides
 * @param {Array<Record<string, any>>} [boardDays]
 * @returns {boolean}
 */
export function isPlanDayHintApplied(hint, dayOverrides, boardDays = []) {
  const dIso = String(hint?.date || "").trim();
  const anchor = String(hint?.anchor || "").trim();
  if (!dIso || !anchor) return false;
  const anchors = existingAnchorsForDate(dIso, dayOverrides, boardDays);
  const hasAnchor = anchors.some((a) => String(a || "").trim().toLowerCase() === anchor.toLowerCase());
  if (!hasAnchor) return false;
  const sugg = String(hint?.suggested_energy || "normal").trim().toLowerCase();
  if (sugg === "light" || sugg === "high") {
    const ov = dayOverrides?.[dIso];
    const boardDay = (boardDays || []).find((d) => d.date === dIso);
    const curEnergy = String(ov?.energy || boardDay?.capacity?.energy || "normal").toLowerCase();
    return curEnergy === sugg;
  }
  return true;
}

/**
 * Apply or remove a single parsed `day_hints` entry on `dayOverrides` (mutating `dayOverrides` cleanly).
 * @param {{ date?: string, anchor?: string, suggested_energy?: string }} hint
 * @param {Record<string, any>} dayOverrides
 * @param {Array<Record<string, any>>} [boardDays]
 * @param {{ forceApply?: boolean }} [opts]
 * @returns {{ applied: boolean, date: string }}
 */
export function togglePlanDayHint(hint, dayOverrides, boardDays = [], { forceApply = false } = {}) {
  const dIso = String(hint?.date || "").trim();
  const anchor = String(hint?.anchor || "").trim();
  if (!dIso || !anchor || !dayOverrides) return { applied: false, date: dIso };

  const already = isPlanDayHintApplied(hint, dayOverrides, boardDays);
  const shouldApply = forceApply ? true : !already;
  const prev = { ...dayOverrides[dIso] };
  const anchors = existingAnchorsForDate(dIso, dayOverrides, boardDays);
  const lowAnchor = anchor.toLowerCase();
  const sugg = String(hint?.suggested_energy || "normal").trim().toLowerCase();

  if (shouldApply) {
    if (!anchors.some((a) => String(a || "").trim().toLowerCase() === lowAnchor)) {
      anchors.push(anchor);
    }
    prev.anchors = anchors;
    if (sugg === "light" || sugg === "high") {
      prev.energy = sugg;
    }
    dayOverrides[dIso] = prev;
    return { applied: true, date: dIso };
  }

  prev.anchors = anchors.filter((a) => String(a || "").trim().toLowerCase() !== lowAnchor);
  if ((sugg === "light" || sugg === "high") && prev.energy === sugg) {
    const boardDay = (boardDays || []).find((d) => d.date === dIso);
    const baseEnergy = String(boardDay?.capacity?.energy || "normal");
    if (baseEnergy === "normal") {
      delete prev.energy;
    } else {
      prev.energy = baseEnergy;
    }
  }
  dayOverrides[dIso] = prev;
  return { applied: false, date: dIso };
}

/**
 * Derive live Step 3 `tight_deadlines` and `big_tasks` warnings from `analyze_horizon()`
 * and current included candidate tasks so unchecking or splitting tasks updates warnings live.
 * @param {Record<string, any> | null | undefined} analysis
 * @param {Array<Record<string, any>>} tasks
 * @param {string[]} [horizonDates]
 */
export function computeStep3Warnings(analysis, tasks = [], horizonDates = []) {
  const analysisDays = Array.isArray(analysis?.days) ? analysis.days : [];
  const horizonEnd =
    (analysisDays.length ? analysisDays[analysisDays.length - 1].date : "") ||
    (horizonDates.length ? horizonDates[horizonDates.length - 1] : "");

  if (Array.isArray(tasks) && tasks.length > 0) {
    const active = tasks.filter((t) => t.included !== false);
    const tightDeadlines = active
      .filter((t) => t.due_date && horizonEnd && String(t.due_date) <= horizonEnd)
      .map((t) => ({
        draft_id: t.draft_id || "",
        title: t.title || "Untitled",
        due_date: String(t.due_date),
        est_minutes: Math.max(5, Number(t.est_minutes) || 30),
      }))
      .sort((a, b) => a.due_date.localeCompare(b.due_date));

    const bigTasks = active
      .filter((t) => (Number(t.est_minutes) || 30) >= 75)
      .map((t) => ({
        draft_id: t.draft_id || "",
        title: t.title || "Untitled",
        est_minutes: Math.max(5, Number(t.est_minutes) || 30),
        split_suggestion: Array.isArray(t.split_suggestion) ? t.split_suggestion : [],
      }))
      .sort((a, b) => b.est_minutes - a.est_minutes);

    return { tightDeadlines, bigTasks, horizonEnd };
  }

  return {
    tightDeadlines: Array.isArray(analysis?.tight_deadlines) ? analysis.tight_deadlines : [],
    bigTasks: Array.isArray(analysis?.big_tasks) ? analysis.big_tasks : [],
    horizonEnd,
  };
}

function splitCandidateInPlan(taskRef) {
  const idx = state.plan.tasks.indexOf(taskRef);
  if (idx < 0 || !Array.isArray(taskRef.split_suggestion) || taskRef.split_suggestion.length < 2) {
    return false;
  }
  const chunks = taskRef.split_suggestion.map((ch, cIdx) => ({
    draft_id: `${taskRef.draft_id}_s${cIdx + 1}`,
    title: ch.title,
    tier: taskRef.tier,
    tag: taskRef.tag,
    effort: ch.effort || taskRef.effort || "medium",
    est_minutes: ch.est_minutes || 30,
    due_date: taskRef.due_date || "",
    preferred_date: "",
    preferred_slot: "anytime",
    estimate_note: "",
    split_suggestion: [],
    included: true,
    source: "split",
  }));
  state.plan.tasks.splice(idx, 1, ...chunks);
  return true;
}

const PLAN_STEP_NAMES = {
  1: "Time",
  2: "Dump & Size",
  3: "Reality Check",
  4: "Draft Days",
};

export function renderPlanView() {
  const step = state.plan.step;
  const mobileEyebrow = $("plan-mobile-step-eyebrow");
  if (mobileEyebrow) {
    mobileEyebrow.textContent = `Step ${step} of 4 · ${PLAN_STEP_NAMES[step] || "Plan"}`;
  }
  for (const pill of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-plan-step]"))) {
    const s = Number(pill.dataset.planStep);
    pill.classList.toggle("active", s === step);
    pill.classList.toggle("done", s < step);
  }
  for (let i = 1; i <= 4; i += 1) {
    const card = $(`plan-step-${i}`);
    if (card) card.hidden = i !== step;
  }

  if (step === 1) renderPlanStep1();
  if (step === 2) renderPlanStep2();
  if (step === 3) renderPlanStep3();
  if (step === 4) renderPlanStep4();
}

function formatPlanDayBadgeText(dateIso) {
  const rawMins = effectivePlanDayRawMins(dateIso);
  if (rawMins === 0) return "Day Off";
  const usable = effectivePlanDayUsableMins(dateIso);
  const energy = effectivePlanDayEnergy(dateIso);
  const isOv = isPlanDayMinsOverride(dateIso);
  if (!isOv && energy === "light") return `${formatMins(usable)} usable · Light`;
  if (!isOv && energy === "high") return `${formatMins(usable)} usable · High`;
  return `${formatMins(usable)} usable`;
}

export function renderPlanStep1() {
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-horizon-days]"))) {
    btn.setAttribute("aria-pressed", String(Number(btn.dataset.horizonDays) === Number(state.plan.horizonDays)));
  }
  $("plan-start-date").value = state.plan.horizonStart || state.today;

  const container = $("plan-day-cards");
  container.replaceChildren();
  const dates = planHorizonDates();

  const updateTotalText = () => {
    const totalUsable = dates.reduce((acc, d) => acc + effectivePlanDayUsableMins(d), 0);
    $("plan-step1-total").textContent = `Total buffered room: ${formatMins(totalUsable)} across ${dates.length} day${dates.length === 1 ? "" : "s"}`;
  };

  for (const dIso of dates) {
    const rawMins = effectivePlanDayRawMins(dIso);
    const defaultRaw = defaultPlanDayRawMins(dIso);
    const ov = state.plan.dayOverrides[dIso] || {};
    const boardDay = state.days.find((d) => d.date === dIso);
    const energy = effectivePlanDayEnergy(dIso);
    const note = ov.note !== undefined ? ov.note : (boardDay?.setting?.note || "");
    const anchors = existingAnchorsForDate(dIso, state.plan.dayOverrides, state.days);

    const row = document.createElement("div");
    row.className = "plan-day-row";

    const top = document.createElement("div");
    top.className = "plan-day-row-top";
    const title = document.createElement("strong");
    title.textContent = formatDayLabel(dIso, state.today);
    const usableLbl = document.createElement("span");
    usableLbl.className = "badge num";
    usableLbl.textContent = formatPlanDayBadgeText(dIso);
    top.append(title, usableLbl);

    const controls = document.createElement("div");
    controls.className = "plan-day-row-controls";

    const chips = document.createElement("div");
    chips.className = "tb-chip-bar";
    for (const mins of [0, 60, 120, 180, 240, 300, 360]) {
      const c = document.createElement("button");
      c.type = "button";
      c.className = "tb-chip";
      c.setAttribute("aria-pressed", String(rawMins === mins));
      const sp = document.createElement("span");
      sp.textContent = mins === 0 ? "Off" : `${mins / 60}h`;
      c.append(sp);
      c.addEventListener("click", () => {
        const nextOv = { ...state.plan.dayOverrides[dIso] };
        if (!boardDay?.capacity?.is_override && mins === defaultRaw) {
          delete nextOv.available_mins;
        } else {
          nextOv.available_mins = mins;
        }
        state.plan.dayOverrides[dIso] = nextOv;
        renderPlanStep1();
      });
      chips.append(c);
    }

    const energySel = document.createElement("select");
    energySel.className = "compact-select";
    energySel.setAttribute("aria-label", `Pace for ${dIso}`);
    for (const [val, lbl] of [["light", "Light pace"], ["normal", "Normal"], ["high", "High focus"]]) {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = lbl;
      energySel.append(opt);
    }
    energySel.value = energy;
    energySel.addEventListener("change", () => {
      state.plan.dayOverrides[dIso] = { ...state.plan.dayOverrides[dIso], energy: energySel.value };
      usableLbl.textContent = formatPlanDayBadgeText(dIso);
      updateTotalText();
    });

    const noteInput = disableAutofill(document.createElement("input"));
    noteInput.type = "text";
    noteInput.className = "plan-day-note-input";
    noteInput.placeholder = "Note (e.g. dinner 6pm)";
    noteInput.value = note;
    noteInput.setAttribute("aria-label", `Note for ${dIso}`);
    noteInput.addEventListener("input", () => {
      state.plan.dayOverrides[dIso] = { ...state.plan.dayOverrides[dIso], note: noteInput.value };
    });

    controls.append(chips, energySel, noteInput);
    row.append(top, controls);

    if (anchors.length > 0) {
      const ancLine = document.createElement("div");
      ancLine.className = "muted tiny";
      ancLine.textContent = `Fixed: ${anchors.join(" · ")}`;
      row.append(ancLine);
    }

    container.append(row);
  }

  updateTotalText();
}

export function renderPlanStep2() {
  const dumpEl = $("plan-brain-dump");
  if (dumpEl.value !== state.plan.brainDump && document.activeElement !== dumpEl) {
    dumpEl.value = state.plan.brainDump;
  }

  const blWrap = $("plan-backlog-pull");
  const blChecks = $("plan-backlog-checks");
  if (state.backlog.length > 0) {
    blWrap.hidden = false;
    blChecks.replaceChildren();
    for (const t of state.backlog.slice(0, 12)) {
      const lbl = document.createElement("label");
      lbl.className = "backlog-check-chip";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = state.plan.selectedBacklogIds.has(t.id);
      cb.addEventListener("change", () => {
        if (cb.checked) state.plan.selectedBacklogIds.add(t.id);
        else state.plan.selectedBacklogIds.delete(t.id);
      });
      const sp = document.createElement("span");
      sp.textContent = `${t.title} (${formatMins(t.est_minutes)})`;
      lbl.append(cb, sp);
      blChecks.append(lbl);
    }
  } else {
    blWrap.hidden = true;
  }

  const hintsEl = $("plan-day-hints");
  if (state.plan.dayHints.length > 0) {
    hintsEl.hidden = false;
    hintsEl.replaceChildren();

    const unappliedCount = state.plan.dayHints.filter(
      (h) => !isPlanDayHintApplied(h, state.plan.dayOverrides, state.days),
    ).length;

    const head = document.createElement("div");
    head.className = "plan-hints-head";
    const headTitle = document.createElement("span");
    headTitle.className = "eyebrow";
    headTitle.textContent = "Detected commitments & pace";
    head.append(headTitle);

    if (unappliedCount >= 2) {
      const allBtn = document.createElement("button");
      allBtn.type = "button";
      allBtn.className = "btn btn-secondary btn-sm plan-hint-all-btn";
      const allSpan = document.createElement("span");
      allSpan.textContent = `Apply all (${unappliedCount})`;
      allBtn.append(allSpan);
      allBtn.addEventListener("click", () => {
        for (const h of state.plan.dayHints) {
          togglePlanDayHint(h, state.plan.dayOverrides, state.days, { forceApply: true });
        }
        ariaNotify(`Applied ${unappliedCount} day commitments.`);
        renderPlanStep2();
      });
      head.append(allBtn);
    }
    hintsEl.append(head);

    const hintList = document.createElement("div");
    hintList.className = "plan-hints-list";
    for (const h of state.plan.dayHints) {
      const applied = isPlanDayHintApplied(h, state.plan.dayOverrides, state.days);
      const sugg = String(h.suggested_energy || "normal").toLowerCase();
      const paceText =
        sugg === "light" ? "Light pace" : sugg === "high" ? "High focus" : "";
      const dayLabel = formatShortDay(h.date, state.today);

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `plan-hint-btn${applied ? " is-applied" : ""}`;
      btn.dataset.hintDate = h.date || "";
      btn.setAttribute("aria-pressed", String(applied));
      btn.setAttribute(
        "aria-label",
        `${applied ? "Remove" : "Apply"} ${dayLabel}: ${h.anchor}${paceText ? ` (${paceText})` : ""}`,
      );

      const copy = document.createElement("span");
      copy.className = "plan-hint-copy";
      const dayStrong = document.createElement("strong");
      dayStrong.textContent = dayLabel;
      const anchorTxt = document.createElement("span");
      anchorTxt.textContent = h.anchor;
      copy.append(dayStrong, anchorTxt);
      if (paceText) {
        const paceBadge = document.createElement("span");
        paceBadge.className = "badge";
        paceBadge.textContent = paceText;
        copy.append(paceBadge);
      }

      const actionTag = document.createElement("span");
      actionTag.className = "plan-hint-action";
      if (applied) {
        actionTag.append(tbIcon("check", "sm"));
        const lbl = document.createElement("span");
        lbl.textContent = "Applied";
        actionTag.append(lbl);
      } else {
        actionTag.append(tbIcon("plus", "sm"));
        const lbl = document.createElement("span");
        lbl.textContent = "Apply";
        actionTag.append(lbl);
      }

      btn.append(copy, actionTag);
      btn.addEventListener("click", () => {
        const res = togglePlanDayHint(h, state.plan.dayOverrides, state.days);
        ariaNotify(
          res.applied
            ? `Applied ${h.anchor} to ${dayLabel}.`
            : `Removed ${h.anchor} from ${dayLabel}.`,
        );
        renderPlanStep2();
      });
      hintList.append(btn);
    }
    hintsEl.append(hintList);
  } else {
    hintsEl.hidden = true;
    hintsEl.replaceChildren();
  }

  const list = $("plan-candidates-list");
  list.replaceChildren();
  const dates = planHorizonDates();

  state.plan.tasks.forEach((task, idx) => {
    const card = document.createElement("div");
    card.className = "candidate-card";

    const row1 = document.createElement("div");
    row1.className = "candidate-row-1";
    const titleInput = disableAutofill(document.createElement("input"));
    titleInput.type = "text";
    titleInput.className = "candidate-title-input";
    titleInput.value = task.title || "";
    titleInput.placeholder = "Task title";
    titleInput.setAttribute("aria-label", "Task title");
    titleInput.addEventListener("input", () => {
      task.title = titleInput.value;
    });
    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn-icon btn-icon-danger";
    rmBtn.append(tbIcon("close"));
    rmBtn.setAttribute("aria-label", "Remove item");
    rmBtn.addEventListener("click", () => {
      state.plan.tasks.splice(idx, 1);
      renderPlanStep2();
    });
    row1.append(titleInput, rmBtn);

    const row2 = document.createElement("div");
    row2.className = "candidate-row-2";

    const tierSel = document.createElement("select");
    tierSel.className = "compact-select";
    tierSel.setAttribute("aria-label", "Priority tier");
    for (const [v, l] of [["must", "Must"], ["should", "Should"], ["want", "Want"]]) {
      const o = document.createElement("option");
      o.value = v;
      o.textContent = l;
      tierSel.append(o);
    }
    tierSel.value = task.tier || "should";
    tierSel.addEventListener("change", () => {
      task.tier = tierSel.value;
    });

    const minsInput = disableAutofill(document.createElement("input"));
    minsInput.type = "number";
    minsInput.min = "5";
    minsInput.max = "300";
    minsInput.step = "5";
    minsInput.value = String(task.est_minutes || 30);
    minsInput.setAttribute("aria-label", "Estimated minutes");
    minsInput.addEventListener("input", () => {
      task.est_minutes = Math.max(5, Number(minsInput.value) || 30);
    });
    const minLbl = document.createElement("span");
    minLbl.className = "muted tiny";
    minLbl.textContent = "min";

    const daySel = document.createElement("select");
    daySel.className = "compact-select";
    daySel.setAttribute("aria-label", "Preferred day");
    const autoOpt = document.createElement("option");
    autoOpt.value = "";
    autoOpt.textContent = "Auto-place day";
    daySel.append(autoOpt);
    for (const d of dates) {
      const o = document.createElement("option");
      o.value = d;
      o.textContent = formatShortDay(d, state.today);
      daySel.append(o);
    }
    daySel.value = task.preferred_date || "";
    daySel.addEventListener("change", () => {
      task.preferred_date = daySel.value;
    });

    row2.append(tierSel, minsInput, minLbl, daySel);
    card.append(row1, row2);

    if (task.estimate_note) {
      const note = document.createElement("div");
      note.className = "muted tiny";
      note.textContent = task.estimate_note;
      card.append(note);
    }

    if (Array.isArray(task.split_suggestion) && task.split_suggestion.length >= 2) {
      const spBox = document.createElement("div");
      spBox.className = "candidate-split-box";
      const spTxt = document.createElement("span");
      spTxt.textContent = `Large item — split into ${task.split_suggestion.length} shorter chunks?`;
      const spBtn = document.createElement("button");
      spBtn.type = "button";
      spBtn.className = "btn btn-secondary btn-sm";
      spBtn.textContent = `Split (${task.split_suggestion.length})`;
      spBtn.addEventListener("click", () => {
        if (splitCandidateInPlan(task)) {
          renderPlanStep2();
        }
      });
      spBox.append(spTxt, spBtn);
      card.append(spBox);
    }

    list.append(card);
  });
}

export function renderPlanStep3() {
  const analysis = state.plan.analysis;
  const note = state.plan.realityNote;
  if (!analysis) return;

  const active = state.plan.tasks.filter((t) => t.included !== false);
  const candMins = active.reduce((acc, t) => acc + (Number(t.est_minutes) || 30), 0);
  const mustMins = active.filter((t) => t.tier === "must").reduce((a, t) => a + (Number(t.est_minutes) || 30), 0);
  const shouldMins = active.filter((t) => t.tier === "should").reduce((a, t) => a + (Number(t.est_minutes) || 30), 0);
  const wantMins = active.filter((t) => t.tier === "want").reduce((a, t) => a + (Number(t.est_minutes) || 30), 0);
  const freeMins = analysis.total_free_mins || 0;
  const gap = candMins - freeMins;

  $("plan-reality-headline").textContent = note?.headline || "Capacity check";
  const badge = $("plan-reality-badge");
  if (gap > 15) {
    badge.textContent = `Over by ${formatMins(gap)}`;
    badge.className = "badge badge-warn";
  } else if (freeMins > 0 && candMins >= freeMins * 0.85) {
    badge.textContent = "Tight Fit";
    badge.className = "badge badge-must";
  } else {
    badge.textContent = "Balanced";
    badge.className = "badge badge-ok";
  }

  $("plan-reality-numbers").textContent = `${formatMins(candMins)} planned / ${formatMins(freeMins)} open room`;
  $("plan-reality-gap").textContent = gap > 0 ? `${formatMins(gap)} over` : `${formatMins(Math.abs(gap))} margin`;

  applyCapacityBar("plan-reality", {
    usable_mins: freeMins,
    planned_mins: candMins,
    must_mins: mustMins,
    should_mins: shouldMins,
    want_mins: wantMins,
    load_pct: freeMins > 0 ? Math.round((candMins / freeMins) * 100) : 100,
    status: gap > 15 ? "over" : "comfortable",
  });

  $("plan-reality-observation").textContent = note?.observation || "";
  const suggEl = $("plan-reality-suggestions");
  suggEl.replaceChildren();
  for (const s of note?.suggestions || []) {
    const li = document.createElement("li");
    li.textContent = s;
    suggEl.append(li);
  }

  // Render analyze_horizon() tight_deadlines & big_tasks warnings
  const warningsWrap = $("plan-reality-warnings");
  if (warningsWrap) {
    warningsWrap.replaceChildren();
    const { tightDeadlines, bigTasks } = computeStep3Warnings(
      analysis,
      state.plan.tasks,
      planHorizonDates(),
    );

    if (tightDeadlines.length > 0) {
      const card = document.createElement("div");
      card.className = "plan-warning-card is-deadline";

      const head = document.createElement("div");
      head.className = "plan-warning-head";
      const lbl = document.createElement("strong");
      lbl.textContent = `Tight deadlines in this window (${tightDeadlines.length})`;
      head.append(tbIcon("alert", "sm"), lbl);
      card.append(head);

      const ul = document.createElement("ul");
      ul.className = "plan-warning-list";
      for (const item of tightDeadlines) {
        const li = document.createElement("li");
        const name = document.createElement("span");
        name.textContent = item.title;
        const meta = document.createElement("span");
        meta.className = "badge badge-danger num";
        meta.textContent = `Due ${formatShortDay(item.due_date, state.today)} · ${formatMins(item.est_minutes)}`;
        li.append(name, meta);
        ul.append(li);
      }
      card.append(ul);
      warningsWrap.append(card);
    }

    if (bigTasks.length > 0) {
      const card = document.createElement("div");
      card.className = "plan-warning-card is-big";

      const head = document.createElement("div");
      head.className = "plan-warning-head";
      const lbl = document.createElement("strong");
      lbl.textContent = `Large blocks >= 75m (${bigTasks.length})`;
      head.append(tbIcon("info", "sm"), lbl);
      card.append(head);

      const ul = document.createElement("ul");
      ul.className = "plan-warning-list";
      for (const item of bigTasks) {
        const li = document.createElement("li");
        const name = document.createElement("span");
        name.textContent = item.title;

        const right = document.createElement("div");
        right.className = "inline-row";
        const minsBadge = document.createElement("span");
        minsBadge.className = "badge badge-warn num";
        minsBadge.textContent = formatMins(item.est_minutes);
        right.append(minsBadge);

        const matchingTask = state.plan.tasks.find(
          (t) =>
            (item.draft_id && t.draft_id === item.draft_id) ||
            (!item.draft_id && t.title === item.title),
        );
        if (matchingTask && Array.isArray(matchingTask.split_suggestion) && matchingTask.split_suggestion.length >= 2) {
          const spBtn = document.createElement("button");
          spBtn.type = "button";
          spBtn.className = "btn btn-secondary btn-sm";
          const spSpan = document.createElement("span");
          spSpan.textContent = `Split (${matchingTask.split_suggestion.length})`;
          spBtn.append(spSpan);
          spBtn.addEventListener("click", () => {
            if (splitCandidateInPlan(matchingTask)) {
              ariaNotify(`Split "${matchingTask.title}" into shorter chunks.`);
              renderPlanStep3();
            }
          });
          right.append(spBtn);
        }

        li.append(name, right);
        ul.append(li);
      }
      card.append(ul);
      warningsWrap.append(card);
    }

    warningsWrap.hidden = tightDeadlines.length === 0 && bigTasks.length === 0;
  }

  const list = $("plan-reality-list");
  list.replaceChildren();
  for (const task of state.plan.tasks) {
    const included = task.included !== false;
    const row = document.createElement("div");
    row.className = `reality-item${included ? "" : " excluded"}`;

    const left = document.createElement("label");
    left.className = "reality-item-left";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = included;
    cb.addEventListener("change", () => {
      task.included = cb.checked;
      renderPlanStep3();
    });
    const title = document.createElement("span");
    title.textContent = task.title;
    left.append(cb, title);

    const right = document.createElement("div");
    right.className = "inline-row";
    const tBadge = document.createElement("span");
    tBadge.className = `badge badge-${task.tier || "should"}`;
    tBadge.textContent = TIER_LABELS[task.tier] || "Should";
    const mLbl = document.createElement("span");
    mLbl.className = "muted tiny num";
    mLbl.textContent = formatMins(task.est_minutes);
    right.append(tBadge, mLbl);

    row.append(left, right);
    list.append(row);
  }
}

export function renderPlanStep4() {
  const draft = state.plan.draft;
  if (!draft) return;
  $("plan-draft-note").textContent = state.plan.planNote || "";

  const dates = (draft.days || []).map((d) => d.date);
  const allItems = [...(draft.placed || []), ...(draft.overflow || [])];
  const byDate = new Map(dates.map((d) => [d, []]));
  const overflow = [];
  for (const item of allItems) {
    if (item.scheduled_date && byDate.has(item.scheduled_date)) {
      byDate.get(item.scheduled_date).push(item);
    } else {
      overflow.push(item);
    }
  }

  const wrap = $("plan-draft-days");
  wrap.replaceChildren();

  for (const dObj of draft.days || []) {
    const items = byDate.get(dObj.date) || [];
    const draftMins = items.reduce((a, t) => a + (Number(t.est_minutes) || 30), 0);
    const totalMins = (dObj.already_planned_mins || 0) + draftMins;
    const usable = dObj.capacity.usable_mins || 0;

    const box = document.createElement("div");
    box.className = "draft-day-box";

    const head = document.createElement("div");
    head.className = "plan-day-row-top";
    const title = document.createElement("strong");
    title.textContent = formatDayLabel(dObj.date, state.today);
    const stat = document.createElement("span");
    stat.className = `badge num${totalMins > usable ? " badge-warn" : " badge-ok"}`;
    stat.textContent = `${formatMins(totalMins)} / ${formatMins(usable)}`;
    head.append(title, stat);
    box.append(head);

    if (!items.length) {
      const p = document.createElement("p");
      p.className = "muted tiny";
      p.textContent = dObj.already_planned_mins ? "Only previously scheduled items on this day." : "Open day.";
      box.append(p);
    } else {
      for (const item of items) {
        box.append(buildDraftTaskRow(item, dates));
      }
    }
    wrap.append(box);
  }

  const ovWrap = $("plan-draft-overflow");
  const ovList = $("plan-draft-overflow-list");
  if (overflow.length > 0) {
    ovWrap.hidden = false;
    ovList.replaceChildren();
    for (const item of overflow) {
      ovList.append(buildDraftTaskRow(item, dates));
    }
  } else {
    ovWrap.hidden = true;
  }
}

export function buildDraftTaskRow(item, dates) {
  const row = document.createElement("div");
  row.className = "draft-task-row";

  const left = document.createElement("div");
  const t = document.createElement("strong");
  t.textContent = item.title;
  const sub = document.createElement("div");
  sub.className = "muted tiny num";
  sub.textContent = `${TIER_LABELS[item.tier] || "Should"} · ${formatMins(item.est_minutes)}${item.time_slot && item.time_slot !== "anytime" ? ` · ${SLOT_LABELS[item.time_slot]}` : ""}`;
  left.append(t, sub);

  const sel = document.createElement("select");
  sel.className = "compact-select";
  sel.setAttribute("aria-label", `Assign day for ${item.title}`);
  for (const d of dates) {
    const o = document.createElement("option");
    o.value = d;
    o.textContent = formatShortDay(d, state.today);
    sel.append(o);
  }
  const blOpt = document.createElement("option");
  blOpt.value = "";
  blOpt.textContent = "Backlog";
  sel.append(blOpt);
  sel.value = item.scheduled_date || "";
  sel.addEventListener("change", () => {
    item.scheduled_date = sel.value;
    renderPlanStep4();
  });

  row.append(left, sel);
  return row;
}

export async function runPlanStep1Next() {
  if (!state.plan.sessionId) await initOrResumePlan({ forceNew: true });
  try {
    await apiFetch(`/api/plan/sessions/${encodeURIComponent(state.plan.sessionId)}`, {
      method: "PATCH",
      body: {
        horizon_start: state.plan.horizonStart,
        horizon_days: state.plan.horizonDays,
        current_step: 2,
        state: { day_overrides: state.plan.dayOverrides },
      },
    });
    state.plan.step = 2;
    renderPlanView();
  } catch (err) {
    showToast(err.message || "Could not save horizon.", { tone: "danger" });
  }
}

export async function runPlanParseDump() {
  const dump = $("plan-brain-dump").value.trim();
  const blIds = Array.from(state.plan.selectedBacklogIds);
  const attachedFile = state.plan.dumpFile;
  if (!dump && !blIds.length && !attachedFile) {
    showToast("Type a few tasks, attach a photo/PDF, or select from Backlog first.", { tone: "warn" });
    return;
  }
  state.plan.brainDump = dump;
  const btn = $("plan-parse-btn");
  const statusEl = $("plan-parse-status");
  setButtonLoading(btn, true);
  statusEl.textContent = attachedFile
    ? "Reading attachment and estimating durations..."
    : "Estimating durations and splitting big items...";
  try {
    let bodyPayload;
    if (attachedFile) {
      const fd = new FormData();
      if (dump) fd.append("brain_dump", dump);
      if (blIds.length) fd.append("include_backlog_ids", JSON.stringify(blIds));
      fd.append("file", attachedFile, attachedFile.name || "attachment");
      bodyPayload = fd;
    } else {
      bodyPayload = { brain_dump: dump, include_backlog_ids: blIds };
    }
    const res = await apiFetch(`/api/plan/sessions/${encodeURIComponent(state.plan.sessionId)}/parse`, {
      method: "POST",
      body: bodyPayload,
    });
    state.plan.tasks = res.tasks || [];
    state.plan.dayHints = res.day_hints || [];
    statusEl.textContent = `Drafted ${state.plan.tasks.length} item${state.plan.tasks.length === 1 ? "" : "s"}. Edit or split anything below.`;
    renderPlanStep2();
  } catch (err) {
    statusEl.textContent = "";
    showToast(err.message || "Could not unpack list.", { tone: "danger" });
  } finally {
    setButtonLoading(btn, false);
  }
}

export async function runPlanRealityCheck() {
  if (
    !state.plan.tasks.length &&
    ($("plan-brain-dump").value.trim() || state.plan.dumpFile || state.plan.selectedBacklogIds.size > 0)
  ) {
    await runPlanParseDump();
  }
  const btn = $("plan-to-step3-btn");
  setButtonLoading(btn, true);
  try {
    const res = await apiFetch(`/api/plan/sessions/${encodeURIComponent(state.plan.sessionId)}/reality-check`, {
      method: "POST",
      body: { tasks: state.plan.tasks, day_overrides: state.plan.dayOverrides },
    });
    state.plan.analysis = res.analysis;
    state.plan.realityNote = res.reality_note;
    state.plan.step = 3;
    renderPlanView();
  } catch (err) {
    showToast(err.message || "Could not run reality check.", { tone: "danger" });
  } finally {
    setButtonLoading(btn, false);
  }
}

export async function runPlanDraft() {
  const btn = $("plan-to-step4-btn");
  setButtonLoading(btn, true);
  try {
    const res = await apiFetch(`/api/plan/sessions/${encodeURIComponent(state.plan.sessionId)}/draft`, {
      method: "POST",
      body: { tasks: state.plan.tasks, day_overrides: state.plan.dayOverrides },
    });
    state.plan.draft = res.draft;
    state.plan.planNote = res.plan_note || "";
    state.plan.step = 4;
    renderPlanView();
  } catch (err) {
    showToast(err.message || "Could not draft schedule.", { tone: "danger" });
  } finally {
    setButtonLoading(btn, false);
  }
}

export async function runPlanApply() {
  const draft = state.plan.draft;
  if (!draft) return;
  const items = [...(draft.placed || []), ...(draft.overflow || [])];
  const btn = $("plan-apply-btn");
  setButtonLoading(btn, true);
  try {
    const res = await apiFetch(`/api/plan/sessions/${encodeURIComponent(state.plan.sessionId)}/apply`, {
      method: "POST",
      body: { tasks: items, day_overrides: state.plan.dayOverrides },
    });
    state.plan.sessionId = "";
    state.plan.tasks = [];
    state.plan.draft = null;
    state.plan.brainDump = "";
    clearPlanDumpFile();
    state.plan.selectedBacklogIds.clear();
    await loadBoard({ silent: true });
    appHooks.switchTab("today");
    showToast(
      res.replayed ? "This plan was already applied." : `Added ${res.created_count + res.updated_count} tasks to your schedule.`,
      { tone: "ok" },
    );
  } catch (err) {
    showToast(err.message || "Could not apply plan.", { tone: "danger" });
  } finally {
    setButtonLoading(btn, false);
  }
}
