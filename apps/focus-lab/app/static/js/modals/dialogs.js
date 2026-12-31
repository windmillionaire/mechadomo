import { closeDialog, focusIfFinePointer, openDialog } from "toolbox-ui";
import { apiJson } from "../api.js";
import { $, confirmAction, setBtnLabel, showToast } from "../dom.js";
import { effortDisplay, localDateIso, prettyShortDate } from "../format.js";
import { actions, enabledMetrics, state } from "../state.js";

// ── Guided 2-Step Experimental Design Wizard ─────────────────────────────────

const PRESET_STARTER_PROMPTS = {
  focus: "Help me stay focused and start tasks with less friction.",
  sleep: "Fall asleep faster, stay asleep, and get 7.5+ hours of restful sleep.",
  energy: "Avoid my afternoon energy slump and stay steady through the day.",
  custom: "",
};

function setWizardStep(stepNum) {
  state.designWizard.step = stepNum;
  const s1 = $("design-step1-form");
  const s2 = $("design-step2-form");
  const ind1 = $("wizard-ind-1");
  const ind2 = $("wizard-ind-2");
  if (s1) s1.hidden = stepNum !== 1;
  if (s2) s2.hidden = stepNum !== 2;
  if (ind1) {
    if (stepNum === 1) ind1.setAttribute("aria-current", "step");
    else ind1.removeAttribute("aria-current");
    ind1.classList.toggle("is-done", stepNum > 1);
  }
  if (ind2) {
    if (stepNum === 2) ind2.setAttribute("aria-current", "step");
    else ind2.removeAttribute("aria-current");
  }
}

function syncWizardPresetChips() {
  const active = state.designWizard.presetHint || "";
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#design-preset-chips [data-preset-hint]")
  )) {
    btn.setAttribute("aria-pressed", String(btn.dataset.presetHint === active));
  }
}

function selectWizardOption(idx) {
  const opts = state.designWizard.options || [];
  const chosen = opts[idx] || opts[0];
  if (!chosen) return;
  state.designWizard.selectedIndex = idx;

  for (const card of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#design-options-list .design-option-card")
  )) {
    card.setAttribute("aria-pressed", String(Number(card.dataset.optIndex) === idx));
  }

  $("design-edit-title").value = chosen.title || "";
  $("design-edit-rule").value = chosen.rule_text || "";
  const tdSel = $("design-edit-days");
  const tdVal = String(chosen.target_days || 7);
  if (![...tdSel.options].some((o) => o.value === tdVal)) {
    tdSel.value = "7";
  } else {
    tdSel.value = tdVal;
  }
  $("design-edit-reminder").value = chosen.suggested_reminder_time || "";
}

function renderWizardStep2() {
  const wiz = state.designWizard;
  const sumEl = $("design-summary");
  if (sumEl) sumEl.textContent = wiz.summary || "Choose the experiment that feels easiest to test first.";

  const cfEl = $("design-confounding-box");
  if (cfEl) {
    if (wiz.confoundingNote) {
      cfEl.textContent = `Note on concurrent trials: ${wiz.confoundingNote}`;
      cfEl.hidden = false;
    } else {
      cfEl.textContent = "";
      cfEl.hidden = true;
    }
  }

  const list = $("design-options-list");
  if (!list) return;
  list.replaceChildren();

  (wiz.options || []).forEach((opt, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "design-option-card";
    btn.dataset.optIndex = String(idx);
    btn.setAttribute("aria-pressed", String(idx === wiz.selectedIndex));

    const head = document.createElement("div");
    head.className = "exp-card-head";

    const titleWrap = document.createElement("div");
    titleWrap.className = "exp-title-row";
    const strong = document.createElement("strong");
    strong.className = "design-option-title";
    strong.textContent = opt.title;
    titleWrap.append(strong);
    if (idx === 0) {
      const rec = document.createElement("span");
      rec.className = "badge badge-accent";
      rec.textContent = "Recommended";
      titleWrap.append(rec);
    }

    const badges = document.createElement("div");
    badges.className = "exp-meta-row";
    const kindB = document.createElement("span");
    kindB.className = "badge";
    kindB.textContent = opt.kind === "tactic" ? "Tactic" : "Lever";
    badges.append(kindB);

    if (opt.kind !== "tactic" && opt.metric) {
      const m = opt.metric;
      const mBits = [m.label];
      if (m.unit) mBits.push(`(${m.unit})`);
      if (Number(m.lag_days) >= 1) mBits.push("+1d");
      if (m.source === "health") mBits.push("Health");
      const mb = document.createElement("span");
      mb.className = m.source === "health" ? "badge badge-accent" : "badge";
      mb.textContent = mBits.join(" ");
      badges.append(mb);
    }

    const daysB = document.createElement("span");
    daysB.className = "badge num";
    daysB.textContent = `${opt.target_days || 7}d`;
    badges.append(daysB);

    const effB = document.createElement("span");
    effB.className = "badge";
    effB.textContent = effortDisplay(opt.effort);
    badges.append(effB);

    if (opt.track_time) {
      const ttB = document.createElement("span");
      ttB.className = "badge";
      ttB.textContent = "Timed";
      badges.append(ttB);
    }

    head.append(titleWrap, badges);

    const rule = document.createElement("span");
    rule.className = "design-option-rule";
    rule.textContent = opt.rule_text;

    btn.append(head, rule);

    if (opt.why_it_helps) {
      const why = document.createElement("span");
      why.className = "muted tiny";
      why.textContent = opt.why_it_helps;
      btn.append(why);
    }
    if (opt.confounding_warning) {
      const cw = document.createElement("span");
      cw.className = "tiny exp-confound-inline";
      cw.textContent = opt.confounding_warning;
      btn.append(cw);
    }

    btn.addEventListener("click", () => selectWizardOption(idx));
    list.append(btn);
  });

  selectWizardOption(wiz.selectedIndex || 0);
}

export function openDesignWizardDialog({ presetHint = "" } = {}) {
  state.designWizard = {
    step: 1,
    presetHint: presetHint || "",
    goalText: PRESET_STARTER_PROMPTS[presetHint] || "",
    summary: "",
    confoundingNote: "",
    options: [],
    selectedIndex: 0,
  };
  const goalEl = $("design-goal-input");
  if (goalEl) goalEl.value = state.designWizard.goalText;
  const tweakDet = $("design-tweak-disclosure");
  if (tweakDet) tweakDet.open = false;

  setWizardStep(1);
  syncWizardPresetChips();
  openDialog($("design-exp-dialog"), { initialFocus: goalEl });
  focusIfFinePointer(goalEl);
}

async function submitDesignStep1(e) {
  e.preventDefault();
  const goalText = $("design-goal-input")?.value.trim() || "";
  const presetHint = state.designWizard.presetHint || "";
  if (!goalText && !presetHint) {
    showToast("Describe what you want to improve or pick a quick start.", { tone: "warm" });
    focusIfFinePointer($("design-goal-input"));
    return;
  }
  state.designWizard.goalText = goalText;

  const btn = $("design-generate-btn");
  if (btn) {
    btn.dataset.loading = "true";
    btn.disabled = true;
  }
  try {
    const res = await apiJson("/api/experiments/design", {
      method: "POST",
      body: JSON.stringify({ goal_text: goalText, preset_hint: presetHint }),
    });
    state.designWizard.summary = res.summary || "";
    state.designWizard.confoundingNote = res.confounding_note || "";
    state.designWizard.options = Array.isArray(res.options) ? res.options : [];
    state.designWizard.selectedIndex = 0;
    renderWizardStep2();
    setWizardStep(2);
  } catch (err) {
    showToast(err.message || "Could not design experiment", { tone: "danger" });
  } finally {
    if (btn) {
      btn.dataset.loading = "false";
      btn.disabled = false;
    }
  }
}

async function submitDesignStep2(e) {
  e.preventDefault();
  const wiz = state.designWizard;
  const chosen = wiz.options[wiz.selectedIndex] || wiz.options[0];
  if (!chosen) return;

  const title = $("design-edit-title")?.value.trim() || chosen.title;
  const ruleText = $("design-edit-rule")?.value.trim() || chosen.rule_text;
  const targetDays = Number($("design-edit-days")?.value) || chosen.target_days || 7;
  const reminderTime = $("design-edit-reminder")?.value.trim() || "";

  const btn = $("design-start-btn");
  if (btn) btn.disabled = true;
  try {
    const res = await apiJson("/api/experiments", {
      method: "POST",
      body: JSON.stringify({
        title,
        rule_text: ruleText,
        why_it_helps: chosen.why_it_helps || "",
        kind: chosen.kind || "lever",
        effort: chosen.effort || "low",
        target_metric: chosen.metric?.key || "",
        metric: chosen.kind === "lever" ? chosen.metric || null : null,
        track_time: Boolean(chosen.track_time),
        target_days: targetDays,
        reminder_time: reminderTime,
        status: "active",
        start_date: localDateIso(),
      }),
    });
    const newId = res?.experiment?.id || "";
    closeDialog($("design-exp-dialog"), "ok");
    showToast(`Started "${title}"`, { tone: "ok" });
    state.experimentsFilter = "active";
    await actions.loadDashboard();
    if (newId) {
      actions.openExperimentDetail(newId);
    } else {
      actions.switchView("experiments");
    }
  } catch (err) {
    showToast(err.message || "Could not start experiment", { tone: "danger" });
  } finally {
    if (btn) btn.disabled = false;
  }
}

// ── Guided Add Habit Modal (Simple Arbitrary Habit + Optional Reminder) ──────

const HABIT_STARTERS = {
  daylight: {
    title: "2 minutes of daylight",
    rule: "Step outside or by an open window right after waking.",
    effort: "low",
    time: "07:30",
    days: [],
  },
  water: {
    title: "Morning glass of water",
    rule: "Drink a full glass of water before coffee or screens.",
    effort: "low",
    time: "07:45",
    days: [],
  },
  supplement: {
    title: "Take daily supplement",
    rule: "Keep the bottle next to breakfast or toothbrush.",
    effort: "low",
    time: "08:00",
    days: [],
  },
  winddown: {
    title: "10-minute evening wind-down",
    rule: "Dim lights and put phone on the charger away from bed.",
    effort: "low",
    time: "21:30",
    days: [],
  },
  tidy: {
    title: "5-minute evening reset",
    rule: "Clear desk and set out tomorrow's essentials.",
    effort: "low",
    time: "20:30",
    days: [1, 2, 3, 4, 5],
  },
};

function syncAddHabitEffortUi() {
  const cur = state.habitDraft.effort || "low";
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#add-habit-effort-row [data-habit-effort]")
  )) {
    btn.setAttribute("aria-pressed", String(btn.dataset.habitEffort === cur));
  }
}

function syncAddHabitDaysUi() {
  const raw = state.habitDraft.daysOfWeek || [];
  const activeSet = new Set(raw.length === 0 ? [0, 1, 2, 3, 4, 5, 6] : raw);
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#add-habit-days-grid .reminder-day-btn")
  )) {
    const d = Number(btn.dataset.habitRemDay);
    btn.setAttribute("aria-pressed", String(activeSet.has(d)));
  }
  const sortedKey = [...activeSet].sort((a, b) => a - b).join(",");
  const activePreset =
    activeSet.size === 7
      ? "daily"
      : sortedKey === "1,2,3,4,5"
        ? "weekdays"
        : sortedKey === "0,6"
          ? "weekends"
          : "";
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#add-habit-dialog [data-habit-rem-preset]")
  )) {
    btn.setAttribute("aria-pressed", String(btn.dataset.habitRemPreset === activePreset));
  }
}

function syncAddHabitReminderVisibility() {
  const enabled = Boolean($("add-habit-remind-toggle")?.checked);
  state.habitDraft.remindEnabled = enabled;
  const fields = $("add-habit-remind-fields");
  if (fields) fields.hidden = !enabled;
}

export function openAddHabitDialog() {
  state.habitDraft = {
    effort: "low",
    remindEnabled: false,
    daysOfWeek: [],
  };
  $("add-habit-form")?.reset();
  $("add-habit-remind-toggle").checked = false;
  $("add-habit-remind-time").value = "08:00";
  $("add-habit-skip-done").checked = true;
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#add-habit-starters [data-habit-starter]")
  )) {
    btn.setAttribute("aria-pressed", "false");
  }
  syncAddHabitEffortUi();
  syncAddHabitDaysUi();
  syncAddHabitReminderVisibility();
  const nameEl = $("add-habit-name");
  openDialog($("add-habit-dialog"), { initialFocus: nameEl });
  focusIfFinePointer(nameEl);
}

async function submitAddHabitForm(e) {
  e.preventDefault();
  const title = $("add-habit-name")?.value.trim() || "";
  if (!title) {
    focusIfFinePointer($("add-habit-name"));
    return;
  }
  const ruleText = $("add-habit-rule")?.value.trim() || "";
  const remindEnabled = Boolean($("add-habit-remind-toggle")?.checked);
  const reminderTime = remindEnabled ? $("add-habit-remind-time")?.value.trim() || "" : "";
  const reminderDays = remindEnabled ? normalizedDaysForSave(state.habitDraft.daysOfWeek) : [];
  const skipIfDone = Boolean($("add-habit-skip-done")?.checked);

  const btn = $("add-habit-submit-btn");
  if (btn) btn.disabled = true;
  try {
    await apiJson("/api/experiments", {
      method: "POST",
      body: JSON.stringify({
        title,
        rule_text: ruleText,
        kind: "lever",
        effort: state.habitDraft.effort || "low",
        status: "playbook",
        start_date: localDateIso(),
        reminder_time: reminderTime,
        reminder_days: reminderDays,
        reminder_skip_if_done: skipIfDone,
      }),
    });
    closeDialog($("add-habit-dialog"), "ok");
    showToast(
      reminderTime ? `Added "${title}" with reminder` : `Added "${title}" to Habits`,
      { tone: "ok" },
    );
    await actions.loadDashboard();
    actions.switchView("habits");
  } catch (err) {
    showToast(err.message || "Could not add habit", { tone: "danger" });
  } finally {
    if (btn) btn.disabled = false;
  }
}

// ── Manual Add / Edit Experiment or Habit Modal ──────────────────────────────

function populateTargetMetricSelect(selectedKey = "") {
  const sel = $("custom-exp-metric");
  if (!sel) return;
  sel.replaceChildren();
  const list = enabledMetrics();
  for (const m of list) {
    const opt = document.createElement("option");
    opt.value = m.key;
    opt.textContent = Number(m.lag_days) >= 1 ? `${m.label} (+1d lag)` : m.label;
    sel.append(opt);
  }
  if (selectedKey && list.some((m) => m.key === selectedKey)) {
    sel.value = selectedKey;
  } else if (list.length) {
    sel.value = list[0].key;
  }
}

function syncCustomExpKindUi() {
  const isTactic = $("custom-exp-kind")?.value === "tactic";
  const mRow = $("custom-exp-metric-row");
  const ttWrap = $("custom-exp-track-time-wrap");
  if (mRow) mRow.hidden = isTactic;
  if (ttWrap) ttWrap.hidden = isTactic;
}

function clearDynamicExpDaysOption() {
  const sel = $("custom-exp-days");
  if (!sel) return;
  for (const opt of sel.querySelectorAll('option[data-dynamic-days="true"]')) {
    opt.remove();
  }
}

export function openCreateExperimentDialog() {
  state.editExpId = "";
  state.createAsHabit = false;
  $("custom-exp-title").textContent = "New experiment";
  clearDynamicExpDaysOption();
  $("custom-exp-form").reset();
  $("custom-exp-kind").value = "lever";
  $("custom-exp-effort").value = "low";
  $("custom-exp-days").value = "7";
  $("custom-exp-track-time").checked = false;
  $("custom-exp-days-row").hidden = false;
  populateTargetMetricSelect();
  syncCustomExpKindUi();
  setBtnLabel($("custom-exp-submit-btn"), "Start 7-day test");
  openDialog($("custom-exp-dialog"), { initialFocus: $("custom-exp-name") });
  focusIfFinePointer($("custom-exp-name"));
}

export function openEditExperimentDialog(exp) {
  state.editExpId = exp.id;
  state.createAsHabit = exp.status === "playbook";
  $("custom-exp-title").textContent = exp.status === "playbook" ? "Edit habit" : "Edit experiment";
  clearDynamicExpDaysOption();
  $("custom-exp-name").value = exp.title || "";
  $("custom-exp-rule").value = exp.rule_text || "";
  $("custom-exp-kind").value = exp.kind === "tactic" ? "tactic" : "lever";
  $("custom-exp-effort").value = exp.effort || exp.lift || "low";
  $("custom-exp-track-time").checked = Boolean(exp.track_time);
  populateTargetMetricSelect(exp.target_metric || "");
  syncCustomExpKindUi();

  const daysSel = $("custom-exp-days");
  const td = String(exp.target_days || 7);
  if (![...daysSel.options].some((o) => o.value === td)) {
    const dyn = document.createElement("option");
    dyn.value = td;
    dyn.textContent = `${td} days`;
    dyn.dataset.dynamicDays = "true";
    daysSel.append(dyn);
  }
  daysSel.value = td;
  $("custom-exp-days-row").hidden = exp.status === "playbook";
  setBtnLabel($("custom-exp-submit-btn"), "Save changes");
  openDialog($("custom-exp-dialog"), { initialFocus: $("custom-exp-name") });
  focusIfFinePointer($("custom-exp-name"));
}

async function submitCustomExpForm(e) {
  e.preventDefault();
  const title = $("custom-exp-name").value.trim();
  const ruleText = $("custom-exp-rule").value.trim();
  if (!title || !ruleText) return;

  const kind = $("custom-exp-kind").value === "tactic" ? "tactic" : "lever";
  const targetMetric = kind === "lever" ? ($("custom-exp-metric").value || "") : "";
  const trackTime = kind === "lever" && $("custom-exp-track-time").checked;
  const effort = $("custom-exp-effort").value || "low";
  const targetDays = Number($("custom-exp-days").value) || 7;

  const payload = {
    title,
    rule_text: ruleText,
    kind,
    target_metric: targetMetric,
    track_time: trackTime,
    effort,
    target_days: targetDays,
  };

  try {
    if (state.editExpId) {
      await apiJson(`/api/experiments/${encodeURIComponent(state.editExpId)}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
      closeDialog($("custom-exp-dialog"), "");
      state.editExpId = "";
      showToast(`Updated "${title}"`, { tone: "ok" });
      await actions.loadDashboard();
    } else {
      const res = await apiJson("/api/experiments", {
        method: "POST",
        body: JSON.stringify({
          ...payload,
          status: state.createAsHabit ? "playbook" : "active",
          start_date: localDateIso(),
        }),
      });
      closeDialog($("custom-exp-dialog"), "");
      showToast(`Started "${title}"`, { tone: "ok" });
      await actions.loadDashboard();
      if (res?.experiment?.id && !state.createAsHabit) {
        actions.openExperimentDetail(res.experiment.id);
      }
    }
  } catch (err) {
    showToast(err.message || "Could not save experiment", { tone: "danger" });
  }
}

// ── Experiment Review Modal ──────────────────────────────────────────────────

export function openVerdictDialog(exp) {
  state.verdictExpId = exp.id;
  state.verdictExpTitle = exp.title || "";
  state.verdictDraft = {
    helped: exp.verdict_helped || "",
    effort: exp.verdict_effort || "",
    status: exp.status === "shelved" || exp.status === "archived" ? exp.status : "playbook",
  };
  $("verdict-exp-name").textContent = exp.title;
  $("verdict-note").value = exp.verdict_note || "";

  const extendBtn = $("verdict-extend-btn");
  if (extendBtn) {
    extendBtn.hidden = exp.status !== "active";
    extendBtn.disabled = false;
  }

  const impactBox = $("verdict-impact-box");
  impactBox.replaceChildren();
  const doneN = Number(exp.cycle_done) || 0;
  const elapsedN = Number(exp.elapsed_days) || 1;
  const targetN = Number(exp.target_days) || 7;
  const endTxt = exp.target_end_date ? ` · ends ${prettyShortDate(exp.target_end_date)}` : "";

  const line1 = document.createElement("div");
  line1.className = "tiny num";
  line1.textContent = `${doneN} done ${doneN === 1 ? "day" : "days"} across ${elapsedN} of ${targetN} ${targetN === 1 ? "day" : "days"}${endTxt}.`;
  impactBox.append(line1);

  if (exp.impact?.label) {
    const line2 = document.createElement("strong");
    line2.className = "tiny num";
    line2.textContent = exp.impact.label;
    impactBox.append(line2);
  }
  if (exp.impact?.detail) {
    const line3 = document.createElement("div");
    line3.className = "tiny muted num";
    line3.textContent = exp.impact.detail;
    impactBox.append(line3);
  }
  if (exp.impact?.timing_insight?.summary) {
    const line4 = document.createElement("div");
    line4.className = "tiny num";
    line4.textContent = `Timing: ${exp.impact.timing_insight.summary}`;
    impactBox.append(line4);
  }
  if (exp.confounding_note) {
    const cf = document.createElement("div");
    cf.className = "tiny exp-confound-inline";
    cf.textContent = exp.confounding_note;
    impactBox.append(cf);
  }

  syncVerdictUi();
  openDialog($("verdict-dialog"));
}

async function handleExtendExperiment() {
  if (!state.verdictExpId) return;
  const btn = $("verdict-extend-btn");
  if (btn) btn.disabled = true;
  try {
    const res = await apiJson(`/api/experiments/${encodeURIComponent(state.verdictExpId)}/extend`, {
      method: "POST",
      body: JSON.stringify({ days: 7 }),
    });
    const newTarget = res.experiment?.target_days;
    const title = res.experiment?.title || state.verdictExpTitle || "Experiment";
    closeDialog($("verdict-dialog"), "");
    showToast(
      newTarget ? `Extended "${title}" by 7 days (${newTarget}d trial)` : `Extended "${title}" by 7 days`,
      { tone: "ok" },
    );
    await actions.loadDashboard();
  } catch (err) {
    showToast(err.message || "Could not extend experiment", { tone: "danger" });
  } finally {
    if (btn) btn.disabled = false;
  }
}

function syncVerdictUi() {
  for (const row of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#verdict-form [data-vfield]")
  )) {
    const field = row.dataset.vfield;
    const cur = state.verdictDraft[field];
    for (const btn of /** @type {NodeListOf<HTMLElement>} */ (row.querySelectorAll(".seg-btn"))) {
      btn.setAttribute("aria-pressed", String(btn.dataset.value === cur));
    }
  }
}

async function submitVerdict(e) {
  e.preventDefault();
  if (!state.verdictExpId) return;
  const nextStatus = state.verdictDraft.status;
  try {
    await apiJson(`/api/experiments/${encodeURIComponent(state.verdictExpId)}`, {
      method: "PATCH",
      body: JSON.stringify({
        status: nextStatus,
        verdict_helped: state.verdictDraft.helped,
        verdict_effort: state.verdictDraft.effort,
        verdict_note: $("verdict-note").value.trim(),
      }),
    });
    closeDialog($("verdict-dialog"), "");
    showToast(nextStatus === "playbook" ? "Moved to Habits" : "Saved", { tone: "ok" });
    await actions.loadDashboard();
    if (nextStatus === "playbook") {
      actions.switchView("habits");
    } else if (state.activeView === "detail") {
      actions.switchView("experiments");
    }
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

// ── Reusable Scheduled Reminder Modal ────────────────────────────────────────

const REMINDER_TARGET_LABELS = {
  habit: "Habit",
  experiment: "Experiment",
  checkin: "Daily Check-In",
  custom: "Reminder",
};

function suggestReminderTime(title, body) {
  const txt = `${title || ""} ${body || ""}`;
  if (/\b(wake|waking|daylight|morning|breakfast|protein|am)\b/i.test(txt)) return "07:30";
  if (/\b(lunch|midday|noon|caffeine)\b/i.test(txt)) return "12:00";
  if (/\b(afternoon|2pm|2:30|3pm|dip|snack|taper)\b/i.test(txt)) return "14:30";
  if (/\b(check[\s-]?in|evening|night|bed|sleep|wind\s*down|pm)\b/i.test(txt)) return "20:00";
  return "08:30";
}

function normalizedDaysForSave(selectedDays) {
  const clean = [...new Set((selectedDays || []).map(Number).filter((d) => d >= 0 && d <= 6))].sort(
    (a, b) => a - b,
  );
  if (!clean.length || clean.length >= 7) return [];
  return clean;
}

function syncReminderDaysUi() {
  const raw = state.reminderDraft.daysOfWeek || [];
  const activeSet = new Set(raw.length === 0 ? [0, 1, 2, 3, 4, 5, 6] : raw);
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#reminder-days-grid .reminder-day-btn")
  )) {
    const d = Number(btn.dataset.remDay);
    btn.setAttribute("aria-pressed", String(activeSet.has(d)));
  }
  const sortedKey = [...activeSet].sort((a, b) => a - b).join(",");
  const activePreset =
    activeSet.size === 7
      ? "daily"
      : sortedKey === "1,2,3,4,5"
        ? "weekdays"
        : sortedKey === "0,6"
          ? "weekends"
          : "";
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#reminder-dialog [data-rem-preset]")
  )) {
    btn.setAttribute("aria-pressed", String(btn.dataset.remPreset === activePreset));
  }
}

async function refreshReminderPushBanner() {
  const banner = $("reminder-push-banner");
  const txt = $("reminder-push-banner-text");
  const openBtn = $("reminder-open-settings-btn");
  if (!banner || !txt || !openBtn) return;
  banner.hidden = true;
  openBtn.hidden = true;
  try {
    const info = await apiJson("/api/push/settings");
    if (info?.sample_disabled) {
      txt.textContent = "Saved in Sample Workspace — push notifications are disabled in sample mode.";
      banner.hidden = false;
      return;
    }
    if (!info?.configured) {
      txt.textContent = "Saved to your schedule. Server Web Push is not configured yet.";
      banner.hidden = false;
      return;
    }
    const subs = Array.isArray(info.subscriptions) ? info.subscriptions : [];
    if (!subs.length) {
      txt.textContent = "Turn on notifications for this device in Settings so reminders can arrive.";
      openBtn.hidden = false;
      banner.hidden = false;
      return;
    }
    if (info.preferences?.enabled === false) {
      txt.textContent = "Habits notifications are currently paused in Settings.";
      openBtn.hidden = false;
      banner.hidden = false;
    }
  } catch {
    // Ignore transient push check failures
  }
}

export function openReminderDialog({
  targetType = "custom",
  targetId = "",
  title = "",
  body = "",
  url = "",
  existingReminder = null,
} = {}) {
  const existing =
    existingReminder ||
    (targetId
      ? (state.reminders || []).find((r) => r.target_id === targetId && r.target_type === targetType) ||
        (state.reminders || []).find((r) => r.target_id === targetId) ||
        null
      : null);

  const effType = existing?.target_type || targetType || "custom";
  const effUrl =
    existing?.url ||
    url ||
    (effType === "habit"
      ? "/#tab=habits"
      : effType === "experiment" && targetId
        ? `/#tab=experiments&exp=${targetId}`
        : effType === "checkin"
          ? "/#tab=log&checkin=1"
          : "/#tab=experiments");

  state.reminderDraft = {
    id: existing?.id || "",
    targetType: effType,
    targetId: existing?.target_id || targetId || "",
    targetLabel: title || existing?.title || "",
    url: effUrl,
    daysOfWeek: Array.isArray(existing?.days_of_week) ? [...existing.days_of_week] : [],
  };

  $("reminder-dialog-title").textContent = existing ? "Edit reminder" : "Set reminder";
  const sub = $("reminder-target-sub");
  if (sub) {
    const typeLabel = REMINDER_TARGET_LABELS[effType] || "Reminder";
    const subLabel = title || existing?.title || "";
    if (effType !== "custom" && subLabel) {
      sub.textContent = `${typeLabel} · ${subLabel}`;
      sub.hidden = false;
    } else {
      sub.textContent = "";
      sub.hidden = true;
    }
  }

  $("reminder-title").value = existing?.title || title || "";
  $("reminder-time").value = existing?.time_hhmm || suggestReminderTime(title, body);
  $("reminder-body").value = existing?.body ?? (body || "").slice(0, 260);
  $("reminder-skip-done").checked = existing ? Boolean(existing.skip_if_done) : true;

  const enWrap = $("reminder-enabled-wrap");
  if (enWrap) enWrap.hidden = !existing;
  $("reminder-enabled").checked = existing ? Boolean(existing.enabled) : true;

  const delBtn = $("reminder-delete-btn");
  if (delBtn) delBtn.hidden = !existing;

  setBtnLabel($("reminder-save-btn"), "Save");
  syncReminderDaysUi();
  openDialog($("reminder-dialog"));
  focusIfFinePointer($("reminder-time"));
  refreshReminderPushBanner();
}

async function submitReminderForm(e) {
  e.preventDefault();
  const title = $("reminder-title").value.trim();
  const timeHhmm = $("reminder-time").value.trim();
  if (!title || !timeHhmm) return;

  const draft = state.reminderDraft;
  const payload = {
    title,
    body: $("reminder-body").value.trim(),
    time_hhmm: timeHhmm,
    days_of_week: normalizedDaysForSave(draft.daysOfWeek),
    skip_if_done: $("reminder-skip-done").checked,
    enabled: draft.id ? $("reminder-enabled").checked : true,
    url: draft.url || "/#tab=habits",
  };

  const saveBtn = $("reminder-save-btn");
  if (saveBtn) saveBtn.disabled = true;
  try {
    let res;
    if (draft.id) {
      res = await apiJson(`/api/reminders/${encodeURIComponent(draft.id)}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
    } else {
      res = await apiJson("/api/reminders", {
        method: "POST",
        body: JSON.stringify({
          ...payload,
          target_type: draft.targetType || "custom",
          target_id: draft.targetId || "",
          upsert_by_target: Boolean(draft.targetId),
        }),
      });
    }
    if (Array.isArray(res?.reminders)) {
      state.reminders = res.reminders;
    }
    closeDialog($("reminder-dialog"), "");
    showToast(draft.id ? "Reminder updated" : "Reminder saved", { tone: "ok" });
    await actions.loadDashboard();
  } catch (err) {
    showToast(err.message || "Could not save reminder", { tone: "danger" });
  } finally {
    if (saveBtn) saveBtn.disabled = false;
  }
}

async function deleteActiveReminder() {
  const rid = state.reminderDraft.id;
  if (!rid) return;
  const title = $("reminder-title").value.trim() || "this reminder";
  const ok = await confirmAction({
    title: "Delete reminder?",
    body: `Remove the scheduled reminder for "${title}"?`,
    confirmLabel: "Delete",
    danger: true,
  });
  if (!ok) return;
  try {
    const res = await apiJson(`/api/reminders/${encodeURIComponent(rid)}`, {
      method: "DELETE",
    });
    if (Array.isArray(res?.reminders)) {
      state.reminders = res.reminders;
    }
    closeDialog($("reminder-dialog"), "");
    showToast("Reminder removed", { tone: "warm" });
    await actions.loadDashboard();
  } catch (err) {
    showToast(err.message || "Could not delete reminder", { tone: "danger" });
  }
}

function askAdvisorForReminderPlan() {
  const draft = state.reminderDraft;
  const title = $("reminder-title").value.trim() || draft.targetLabel;
  const body = $("reminder-body").value.trim();
  const typeWord = (REMINDER_TARGET_LABELS[draft.targetType] || "reminder").toLowerCase();
  let prompt;
  if (title && draft.targetType !== "custom") {
    const detail = body ? ` (${body})` : "";
    prompt = `Help me set up a good reminder schedule for my ${typeWord} "${title}"${detail}. Suggest a practical time and days, and give me a 1-click reminder plan I can approve.`;
  } else if (title) {
    prompt = `Help me schedule a low-nag reminder for "${title}" and propose a 1-click reminder plan I can approve.`;
  } else {
    prompt =
      "Look at my habits, active experiments, and current reminders, then propose a calm, low-nag reminder plan I can approve with one click.";
  }
  closeDialog($("reminder-dialog"), "");
  actions.openAdvisorWithPrompt(prompt);
}

export function wireModalEvents() {
  // Guided 2-step experiment designer
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#design-preset-chips [data-preset-hint]")
  )) {
    btn.addEventListener("click", () => {
      const hint = btn.dataset.presetHint || "";
      state.designWizard.presetHint = state.designWizard.presetHint === hint ? "" : hint;
      syncWizardPresetChips();
      const ta = $("design-goal-input");
      if (ta && state.designWizard.presetHint && PRESET_STARTER_PROMPTS[hint]) {
        const cur = ta.value.trim();
        const isStarter = !cur || Object.values(PRESET_STARTER_PROMPTS).includes(cur);
        if (isStarter) ta.value = PRESET_STARTER_PROMPTS[hint];
      }
      focusIfFinePointer(ta);
    });
  }

  $("design-goal-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      $("design-step1-form")?.requestSubmit();
    }
  });
  $("design-step1-form")?.addEventListener("submit", submitDesignStep1);
  $("design-step2-form")?.addEventListener("submit", submitDesignStep2);
  $("design-back-btn")?.addEventListener("click", () => {
    setWizardStep(1);
    focusIfFinePointer($("design-goal-input"));
  });
  $("design-switch-manual-btn")?.addEventListener("click", () => {
    closeDialog($("design-exp-dialog"), "");
    openCreateExperimentDialog();
  });

  // Guided Add Habit modal
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#add-habit-starters [data-habit-starter]")
  )) {
    btn.addEventListener("click", () => {
      const key = btn.dataset.habitStarter || "";
      const tpl = HABIT_STARTERS[key];
      if (!tpl) return;
      for (const other of /** @type {NodeListOf<HTMLElement>} */ (
        document.querySelectorAll("#add-habit-starters [data-habit-starter]")
      )) {
        other.setAttribute("aria-pressed", String(other === btn));
      }
      $("add-habit-name").value = tpl.title;
      $("add-habit-rule").value = tpl.rule;
      state.habitDraft.effort = tpl.effort || "low";
      syncAddHabitEffortUi();
      if (tpl.time) {
        $("add-habit-remind-time").value = tpl.time;
        state.habitDraft.daysOfWeek = [...(tpl.days || [])];
        syncAddHabitDaysUi();
      }
      focusIfFinePointer($("add-habit-name"));
    });
  }

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#add-habit-effort-row [data-habit-effort]")
  )) {
    btn.addEventListener("click", () => {
      state.habitDraft.effort = btn.dataset.habitEffort || "low";
      syncAddHabitEffortUi();
    });
  }

  $("add-habit-remind-toggle")?.addEventListener("change", () => {
    syncAddHabitReminderVisibility();
    const timeEl = $("add-habit-remind-time");
    if ($("add-habit-remind-toggle")?.checked && timeEl && timeEl.value === "08:00") {
      const title = $("add-habit-name")?.value.trim() || "";
      const rule = $("add-habit-rule")?.value.trim() || "";
      if (title) {
        timeEl.value = suggestReminderTime(title, rule);
      }
    }
  });

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#add-habit-dialog [data-habit-rem-preset]")
  )) {
    btn.addEventListener("click", () => {
      const preset = btn.dataset.habitRemPreset;
      if (preset === "daily") state.habitDraft.daysOfWeek = [];
      else if (preset === "weekdays") state.habitDraft.daysOfWeek = [1, 2, 3, 4, 5];
      else if (preset === "weekends") state.habitDraft.daysOfWeek = [0, 6];
      syncAddHabitDaysUi();
    });
  }

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#add-habit-days-grid .reminder-day-btn")
  )) {
    btn.addEventListener("click", () => {
      const d = Number(btn.dataset.habitRemDay);
      const raw = state.habitDraft.daysOfWeek || [];
      const cur = new Set(raw.length === 0 ? [0, 1, 2, 3, 4, 5, 6] : raw);
      if (cur.has(d)) {
        if (cur.size <= 1) return;
        cur.delete(d);
      } else {
        cur.add(d);
      }
      state.habitDraft.daysOfWeek = cur.size === 7 ? [] : [...cur].sort((a, b) => a - b);
      syncAddHabitDaysUi();
    });
  }

  $("add-habit-as-exp-btn")?.addEventListener("click", () => {
    const typed = $("add-habit-name")?.value.trim() || "";
    closeDialog($("add-habit-dialog"), "");
    openDesignWizardDialog();
    if (typed) {
      const goalEl = $("design-goal-input");
      if (goalEl) goalEl.value = typed;
    }
  });
  $("add-habit-form")?.addEventListener("submit", submitAddHabitForm);

  // Manual experiment / habit
  $("custom-exp-kind")?.addEventListener("change", syncCustomExpKindUi);
  $("custom-exp-days")?.addEventListener("change", () => {
    if (!state.editExpId && !state.createAsHabit) {
      const d = Number($("custom-exp-days").value) || 7;
      setBtnLabel($("custom-exp-submit-btn"), `Start ${d}-day test`);
    }
  });
  $("custom-exp-form")?.addEventListener("submit", submitCustomExpForm);

  // Experiment review verdict
  for (const row of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#verdict-form [data-vfield]")
  )) {
    const field = row.dataset.vfield;
    for (const btn of /** @type {NodeListOf<HTMLElement>} */ (row.querySelectorAll(".seg-btn"))) {
      btn.addEventListener("click", () => {
        state.verdictDraft[field] = btn.dataset.value || "";
        syncVerdictUi();
      });
    }
  }
  $("verdict-extend-btn")?.addEventListener("click", handleExtendExperiment);
  $("verdict-form")?.addEventListener("submit", submitVerdict);

  // Scheduled reminder dialog
  $("reminder-form")?.addEventListener("submit", submitReminderForm);
  $("reminder-delete-btn")?.addEventListener("click", deleteActiveReminder);
  $("reminder-ask-ai-btn")?.addEventListener("click", askAdvisorForReminderPlan);
  $("reminder-open-settings-btn")?.addEventListener("click", () => {
    closeDialog($("reminder-dialog"), "");
    actions.openSettingsModal?.({ tab: "app" });
  });

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#reminder-dialog [data-rem-preset]")
  )) {
    btn.addEventListener("click", () => {
      const preset = btn.dataset.remPreset;
      if (preset === "daily") state.reminderDraft.daysOfWeek = [];
      else if (preset === "weekdays") state.reminderDraft.daysOfWeek = [1, 2, 3, 4, 5];
      else if (preset === "weekends") state.reminderDraft.daysOfWeek = [0, 6];
      syncReminderDaysUi();
    });
  }

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#reminder-days-grid .reminder-day-btn")
  )) {
    btn.addEventListener("click", () => {
      const d = Number(btn.dataset.remDay);
      const raw = state.reminderDraft.daysOfWeek || [];
      const cur = new Set(raw.length === 0 ? [0, 1, 2, 3, 4, 5, 6] : raw);
      if (cur.has(d)) {
        if (cur.size <= 1) return;
        cur.delete(d);
      } else {
        cur.add(d);
      }
      state.reminderDraft.daysOfWeek = cur.size === 7 ? [] : [...cur].sort((a, b) => a - b);
      syncReminderDaysUi();
    });
  }
}
