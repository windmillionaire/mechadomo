import { closeDialog, focusIfFinePointer, openDialog } from "toolbox-ui";
import { apiJson } from "../api.js";
import { $, confirmAction, setBtnLabel, showToast } from "../dom.js";
import {
  fmtMetricVal,
  formatClock,
  localDateIso,
  prettyShortDate,
  shiftDate,
} from "../format.js";
import { actions, enabledMetrics, experimentById, metricByKey, state, tagLabelFor } from "../state.js";

// ── New Experiment Modal (Goal Textarea + Expandable Manual Form + Guided AI Handoff) ──

const PRESET_STARTER_PROMPTS = {
  sleep: "Help me design a sleep experiment (e.g., caffeine cutoff, magnesium timing, or wind-down) using my Health sleep data.",
  focus: "Help me design a focus experiment for my work blocks (daily habit or per-session test).",
  energy: "Help me design an experiment to keep afternoon energy steady.",
  timing: "Help me test whether the timing of one of my supplements or medications affects my sleep or focus.",
};

const HEALTH_CATEGORY_LABELS = {
  medications: "Medications & Supplements",
  substances: "Caffeine & Alcohol",
  nutrition: "Nutrition & Meals",
  activity: "Workouts & Walking",
  sleep: "Sleep Inputs",
  vitals: "Vitals",
  symptoms: "Symptoms",
};

function healthFieldsForRole(role) {
  const fields = Array.isArray(state.healthFieldsCatalog) ? state.healthFieldsCatalog : [];
  return fields.filter((f) => Array.isArray(f.usable_as) && f.usable_as.includes(role));
}

function populateHealthVariablePicker(selectId = "design-manual-var-health-field", selectedKey = "") {
  const sel = $(selectId);
  if (!sel) return;
  sel.replaceChildren();
  const fields = healthFieldsForRole("variable");
  const byCat = new Map();
  for (const f of fields) {
    const cat = f.category || "other";
    if (!byCat.has(cat)) byCat.set(cat, []);
    byCat.get(cat).push(f);
  }
  const order = ["medications", "substances", "nutrition", "activity", "sleep", "vitals", "symptoms"];
  const cats = [...order.filter((c) => byCat.has(c)), ...[...byCat.keys()].filter((c) => !order.includes(c))];
  for (const cat of cats) {
    const og = document.createElement("optgroup");
    og.label = HEALTH_CATEGORY_LABELS[cat] || cat;
    for (const f of byCat.get(cat)) {
      const opt = document.createElement("option");
      opt.value = f.key;
      const daysTxt = f.sample_days > 0 ? ` (${f.sample_days}d)` : "";
      opt.textContent = `${f.label}${daysTxt}`;
      og.append(opt);
    }
    sel.append(og);
  }
  if (selectedKey) {
    if (![...sel.options].some((o) => o.value === selectedKey)) {
      const dyn = document.createElement("option");
      dyn.value = selectedKey;
      dyn.textContent = selectedKey.replaceAll("_", " ");
      sel.append(dyn);
    }
    sel.value = selectedKey;
  }
}

function populateManualOutcomePicker(selectId = "design-manual-outcome", selectedKey = "") {
  const sel = $(selectId);
  if (!sel) return;
  sel.replaceChildren();

  const existing = enabledMetrics();
  const existingKeys = new Set(existing.map((m) => m.key));
  if (existing.length) {
    const og = document.createElement("optgroup");
    og.label = "Your tracked outcomes";
    for (const m of existing) {
      const opt = document.createElement("option");
      opt.value = m.key;
      const bits = [m.label];
      if (m.unit) bits.push(`(${m.unit})`);
      if (Number(m.lag_days) >= 1) bits.push("+1d");
      if (m.source === "health") bits.push("· Health");
      opt.textContent = bits.join(" ");
      og.append(opt);
    }
    sel.append(og);
  }

  if (state.healthBridgeConfigured) {
    const healthOuts = healthFieldsForRole("outcome").filter((f) => !existingKeys.has(f.key));
    if (healthOuts.length) {
      const og = document.createElement("optgroup");
      og.label = "Health Tracker outcomes";
      for (const f of healthOuts) {
        const opt = document.createElement("option");
        opt.value = `health:${f.key}`;
        const lag = Number(f.default_lag_days ?? f.lag_days ?? 0) >= 1 ? " +1d" : "";
        const daysTxt = f.sample_days > 0 ? ` (${f.sample_days}d)` : "";
        opt.textContent = `${f.label}${f.unit ? ` (${f.unit})` : ""}${lag}${daysTxt}`;
        og.append(opt);
      }
      sel.append(og);
    }
  }

  if (selectId === "design-manual-outcome") {
    const customOpt = document.createElement("option");
    customOpt.value = "__custom__";
    customOpt.textContent = "+ New manual outcome...";
    sel.append(customOpt);
  }

  if (selectedKey && [...sel.options].some((o) => o.value === selectedKey)) {
    sel.value = selectedKey;
  } else if (sel.options.length) {
    sel.value = sel.options[0].value;
  }
}

function syncManualVariableUi() {
  const cadence = $("design-manual-cadence")?.value || "daily";
  const varSrcSel = $("design-manual-var-source");
  if (varSrcSel) {
    const healthOpt = varSrcSel.querySelector('option[value="health"]');
    if (healthOpt) {
      healthOpt.hidden = !state.healthBridgeConfigured || cadence === "session";
      healthOpt.disabled = !state.healthBridgeConfigured || cadence === "session";
    }
    if (cadence === "session" || !state.healthBridgeConfigured) {
      varSrcSel.value = "manual";
    }
  }
  const varSrc = varSrcSel?.value || "manual";
  const isHealth = varSrc === "health" && state.healthBridgeConfigured && cadence === "daily";

  const manualBox = $("design-manual-var-manual-box");
  const healthBox = $("design-manual-var-health-box");
  if (manualBox) manualBox.hidden = isHealth || cadence === "session";
  if (healthBox) healthBox.hidden = !isHealth;

  const varType = $("design-manual-var-type")?.value || "binary";
  const unitRow = $("design-manual-var-unit-row");
  if (unitRow) unitRow.hidden = varType !== "number";

  if (isHealth) {
    const fieldKey = $("design-manual-var-health-field")?.value || "";
    const meta = (state.healthFieldsCatalog || []).find((f) => f.key === fieldKey) || null;
    const modeSel = $("design-manual-var-health-mode");
    const opSel = $("design-manual-var-rule-op");
    const ruleRow = $("design-manual-var-rule-row");
    const valWrap = $("design-manual-var-rule-val-wrap");
    const valLbl = $("design-manual-var-rule-val-lbl");
    const valInp = $("design-manual-var-rule-val");

    const isBool = meta?.value_type === "boolean";
    const isTime = meta?.value_type === "time_min";
    if (modeSel) {
      const contOpt = modeSel.querySelector('option[value="continuous"]');
      if (contOpt) contOpt.disabled = isBool;
      if (isBool) modeSel.value = "rule";
    }
    const mode = modeSel?.value || "rule";
    if (ruleRow) ruleRow.hidden = mode !== "rule";
    if (mode === "rule" && opSel) {
      const op = opSel.value;
      const needsVal = op !== "bool_true" && op !== "bool_false";
      if (valWrap) valWrap.hidden = !needsVal;
      if (valLbl) valLbl.textContent = isTime ? "Cutoff time (HH:MM)" : `Threshold${meta?.unit ? ` (${meta.unit})` : ""}`;
      if (valInp && needsVal) {
        valInp.placeholder = isTime ? "e.g. 13:00" : meta?.unit === "min" ? "e.g. 30" : "e.g. 100";
      }
    }
  }
}

function syncManualOutcomeUi() {
  const outVal = $("design-manual-outcome")?.value || "";
  const customBox = $("design-manual-custom-outcome");
  if (customBox) customBox.hidden = outVal !== "__custom__";
  const customType = $("design-custom-out-type")?.value || "scale_1_3";
  const unitWrap = $("design-custom-out-unit-wrap");
  if (unitWrap) unitWrap.hidden = customType !== "number";

  const lagSel = $("design-manual-lag");
  if (lagSel && outVal && outVal !== "__custom__") {
    if (outVal.startsWith("health:")) {
      const hk = outVal.slice(7);
      const hm = (state.healthFieldsCatalog || []).find((f) => f.key === hk);
      if (hm) lagSel.value = Number(hm.default_lag_days ?? hm.lag_days ?? 0) >= 1 ? "1" : "0";
    } else {
      const m = (state.metricsConfig || []).find((x) => x.key === outVal);
      if (m) lagSel.value = Number(m.lag_days || 0) >= 1 ? "1" : "0";
    }
  }
}

function setDesignManualExpanded(expanded) {
  state.designModal.manualExpanded = Boolean(expanded);
  const goalSection = $("design-goal-section");
  const panel = $("design-manual-panel");
  const guidedModeBtn = $("design-mode-guided-btn");
  const manualModeBtn = $("design-toggle-manual-btn");
  const guidedBtn = $("design-guided-btn");
  const submitBtn = $("design-manual-submit-btn");

  if (goalSection) goalSection.hidden = state.designModal.manualExpanded;
  if (panel) panel.hidden = !state.designModal.manualExpanded;
  if (guidedModeBtn) {
    guidedModeBtn.setAttribute("aria-pressed", String(!state.designModal.manualExpanded));
  }
  if (manualModeBtn) {
    manualModeBtn.setAttribute("aria-pressed", String(state.designModal.manualExpanded));
  }
  if (guidedBtn) guidedBtn.hidden = state.designModal.manualExpanded;
  if (submitBtn) submitBtn.hidden = !state.designModal.manualExpanded;

  if (state.designModal.manualExpanded) {
    // Seed manual name/rule from goal textarea if empty
    const goalTxt = $("design-goal-input")?.value.trim() || "";
    const titleEl = $("design-manual-title");
    const ruleEl = $("design-manual-rule");
    if (goalTxt && titleEl && !titleEl.value.trim()) {
      titleEl.value = goalTxt.slice(0, 60);
    }
    if (goalTxt && ruleEl && !ruleEl.value.trim()) {
      ruleEl.value = goalTxt.slice(0, 240);
    }
    populateHealthVariablePicker();
    populateManualOutcomePicker("design-manual-outcome");
    syncManualVariableUi();
    syncManualOutcomeUi();
    focusIfFinePointer(titleEl);
  }
}

function syncDesignPresetChips() {
  const active = state.designModal.presetHint || "";
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#design-preset-chips [data-preset-hint]")
  )) {
    btn.setAttribute("aria-pressed", String(btn.dataset.presetHint === active));
  }
}

export function openDesignWizardDialog({ presetHint = "", manual = false } = {}) {
  state.designModal = {
    presetHint: presetHint || "",
    goalText: PRESET_STARTER_PROMPTS[presetHint] || "",
    manualExpanded: Boolean(manual),
  };
  $("design-exp-form")?.reset();
  const goalEl = $("design-goal-input");
  if (goalEl) goalEl.value = state.designModal.goalText;
  syncDesignPresetChips();
  setDesignManualExpanded(Boolean(manual));
  openDialog($("design-exp-dialog"), {
    initialFocus: manual ? $("design-manual-title") : goalEl,
  });
  focusIfFinePointer(manual ? $("design-manual-title") : goalEl);
}

function launchGuidedDesignerFromModal() {
  const goalText = $("design-goal-input")?.value.trim() || "";
  const presetHint = state.designModal.presetHint || "";
  const basePrompt =
    goalText ||
    PRESET_STARTER_PROMPTS[presetHint] ||
    "Help me design a new experiment based on my Health data and current Habits.";
  const prompt = `I want to design a new experiment: ${basePrompt}\n\nWalk me through picking the right Variable (from Health if tracked, or manual), Outcome, cadence (daily vs per-session), lag, and duration — check for any same-outcome conflicts with my active trials first — and give me a 1-click card to start or queue it.`;
  closeDialog($("design-exp-dialog"), "guided");
  actions.openAdvisorWithPrompt(prompt, { newThread: true, autoSend: true });
}

async function submitManualNewExperiment(e) {
  e.preventDefault();
  if (!state.designModal.manualExpanded) {
    launchGuidedDesignerFromModal();
    return;
  }

  const title = $("design-manual-title")?.value.trim() || "";
  const ruleText = $("design-manual-rule")?.value.trim() || title;
  if (!title) {
    showToast("Enter an experiment name first.", { tone: "warm" });
    focusIfFinePointer($("design-manual-title"));
    return;
  }

  const cadence = $("design-manual-cadence")?.value === "session" ? "session" : "daily";
  const varSrc = $("design-manual-var-source")?.value || "manual";
  const lagDays = Number($("design-manual-lag")?.value || "0") >= 1 ? 1 : 0;
  const targetDays = Number($("design-manual-days")?.value) || 7;
  const effort = $("design-manual-effort")?.value || "low";
  const reminderTime = $("design-manual-reminder")?.value.trim() || "";

  /** @type {Record<string, any>} */
  let variableConfig;
  if (varSrc === "health" && cadence === "daily" && state.healthBridgeConfigured) {
    const hfKey = $("design-manual-var-health-field")?.value || "";
    const meta = (state.healthFieldsCatalog || []).find((f) => f.key === hfKey) || null;
    const mode = $("design-manual-var-health-mode")?.value || "rule";
    const isTime = meta?.value_type === "time_min";
    const isBool = meta?.value_type === "boolean";
    if (mode === "rule" || isBool) {
      const op = $("design-manual-var-rule-op")?.value || (isBool ? "bool_true" : "lte");
      const rawVal = $("design-manual-var-rule-val")?.value.trim() || "";
      variableConfig = {
        label: meta?.label || title,
        source: "health",
        type: "health_rule",
        health_field: hfKey,
        rule_op: op,
        rule_value: rawVal || null,
        unit: meta?.unit || (isTime ? "time" : ""),
      };
    } else {
      variableConfig = {
        label: meta?.label || title,
        source: "health",
        type: isTime ? "health_time" : "health_number",
        health_field: hfKey,
        unit: meta?.unit || (isTime ? "time" : ""),
      };
    }
  } else if (cadence === "session") {
    variableConfig = {
      label: title,
      source: "manual",
      type: "session_toggle",
    };
  } else {
    const vtype = $("design-manual-var-type")?.value || "binary";
    const vunit = $("design-manual-var-unit")?.value.trim() || "";
    variableConfig = {
      label: title,
      source: "manual",
      type: vtype,
      unit: vtype === "number" ? vunit : vtype === "timed" ? "time" : "",
    };
  }

  // Resolve Outcome metric
  const rawOutVal = $("design-manual-outcome")?.value || "";
  let targetMetric = "";
  /** @type {Record<string, any> | null} */
  let outcomeConfig = null;

  if (rawOutVal === "__custom__") {
    const cLabel = $("design-custom-out-label")?.value.trim() || "";
    if (!cLabel) {
      showToast("Enter a name for the custom outcome.", { tone: "warm" });
      focusIfFinePointer($("design-custom-out-label"));
      return;
    }
    const cType = $("design-custom-out-type")?.value === "number" ? "number" : "scale_1_3";
    const cUnit = cType === "number" ? $("design-custom-out-unit")?.value.trim() || "" : "";
    const cDir = $("design-custom-out-dir")?.value === "lower" ? "lower" : "higher";
    const cKey = cLabel.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "").slice(0, 32) || "outcome";
    targetMetric = cKey;
    outcomeConfig = {
      key: cKey,
      label: cLabel,
      type: cType,
      unit: cUnit,
      direction: cDir,
      lag_days: lagDays,
      source: "manual",
      enabled: true,
    };
  } else if (rawOutVal.startsWith("health:")) {
    const hk = rawOutVal.slice(7);
    const hm = (state.healthFieldsCatalog || []).find((f) => f.key === hk) || null;
    targetMetric = hk;
    outcomeConfig = {
      key: hk,
      label: hm?.label || hk,
      type: "number",
      unit: hm?.unit || "",
      direction: hm?.good_dir || hm?.direction || "higher",
      lag_days: lagDays,
      source: "health",
      health_field: hk,
      step: hm?.step || 0.5,
      min_val: hm?.min_val ?? 0,
      max_val: hm?.max_val ?? 100,
      enabled: true,
    };
  } else {
    targetMetric = rawOutVal || enabledMetrics()[0]?.key || "focus";
    const existingM = (state.metricsConfig || []).find((m) => m.key === targetMetric);
    if (existingM) {
      outcomeConfig = { ...existingM, lag_days: lagDays, enabled: true };
    }
  }

  const btn = $("design-manual-submit-btn");
  if (btn) btn.disabled = true;
  try {
    const res = await apiJson("/api/experiments", {
      method: "POST",
      body: JSON.stringify({
        title,
        rule_text: ruleText,
        cadence,
        variable_config: variableConfig,
        outcome_config: outcomeConfig,
        target_metric: targetMetric,
        track_time: variableConfig.type === "timed" || variableConfig.type === "health_time",
        effort,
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
        cadence: "daily",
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

// ── Edit Experiment / Habit Modal (Unified Variable -> Outcome Controls) ─────

function minutesToHHMM(mins) {
  if (mins == null || Number.isNaN(Number(mins))) return "";
  const total = ((Math.round(Number(mins)) % 1440) + 1440) % 1440;
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

function clearDynamicExpDaysOption() {
  const sel = $("custom-exp-days");
  if (!sel) return;
  for (const opt of sel.querySelectorAll('option[data-dynamic-days="true"]')) {
    opt.remove();
  }
}

function syncCustomExpVariableUi() {
  const cadence = $("custom-exp-cadence")?.value || "daily";
  const varSrcSel = $("custom-exp-var-source");
  if (varSrcSel) {
    const allowHealth =
      (state.healthBridgeConfigured || varSrcSel.value === "health") && cadence === "daily";
    const healthOpt = varSrcSel.querySelector('option[value="health"]');
    if (healthOpt) {
      healthOpt.hidden = !allowHealth;
      healthOpt.disabled = !allowHealth;
    }
    if (cadence === "session") {
      varSrcSel.value = "manual";
    }
  }
  const varSrc = varSrcSel?.value || "manual";
  const isHealth = varSrc === "health" && cadence === "daily";

  const manualBox = $("custom-exp-var-manual-box");
  const healthBox = $("custom-exp-var-health-box");
  if (manualBox) manualBox.hidden = isHealth || cadence === "session";
  if (healthBox) healthBox.hidden = !isHealth;

  const varType = $("custom-exp-var-type")?.value || "binary";
  const unitRow = $("custom-exp-var-unit-row");
  if (unitRow) unitRow.hidden = varType !== "number";

  if (isHealth) {
    const fieldKey = $("custom-exp-var-health-field")?.value || "";
    const meta = (state.healthFieldsCatalog || []).find((f) => f.key === fieldKey) || null;
    const modeSel = $("custom-exp-var-health-mode");
    const opSel = $("custom-exp-var-rule-op");
    const ruleRow = $("custom-exp-var-rule-row");
    const valWrap = $("custom-exp-var-rule-val-wrap");
    const valLbl = $("custom-exp-var-rule-val-lbl");
    const valInp = $("custom-exp-var-rule-val");

    const isBool = meta?.value_type === "boolean";
    const isTime = meta?.value_type === "time_min";
    if (modeSel) {
      const contOpt = modeSel.querySelector('option[value="continuous"]');
      if (contOpt) contOpt.disabled = isBool;
      if (isBool) modeSel.value = "rule";
    }
    const mode = modeSel?.value || "rule";
    if (ruleRow) ruleRow.hidden = mode !== "rule";
    if (mode === "rule" && opSel) {
      const op = opSel.value;
      const needsVal = op !== "bool_true" && op !== "bool_false";
      if (valWrap) valWrap.hidden = !needsVal;
      if (valLbl) {
        valLbl.textContent = isTime
          ? "Cutoff time (HH:MM)"
          : `Threshold${meta?.unit ? ` (${meta.unit})` : ""}`;
      }
      if (valInp && needsVal) {
        valInp.placeholder = isTime ? "e.g. 13:00" : meta?.unit === "min" ? "e.g. 30" : "e.g. 100";
      }
    }
  }
}

function syncCustomExpOutcomeLag() {
  const outVal = $("custom-exp-metric")?.value || "";
  const lagSel = $("custom-exp-lag");
  if (!lagSel || !outVal) return;
  if (outVal.startsWith("health:")) {
    const hk = outVal.slice(7);
    const hm = (state.healthFieldsCatalog || []).find((f) => f.key === hk);
    if (hm) lagSel.value = Number(hm.default_lag_days ?? hm.lag_days ?? 0) >= 1 ? "1" : "0";
  } else {
    const m = (state.metricsConfig || []).find((x) => x.key === outVal);
    if (m) lagSel.value = Number(m.lag_days || 0) >= 1 ? "1" : "0";
  }
}

export function openCreateExperimentDialog() {
  openDesignWizardDialog({ manual: true });
}

export function openEditExperimentDialog(exp) {
  state.editExpId = exp.id;
  state.createAsHabit = exp.status === "playbook";
  $("custom-exp-title").textContent = exp.status === "playbook" ? "Edit habit" : "Edit experiment";
  clearDynamicExpDaysOption();
  $("custom-exp-name").value = exp.title || "";
  $("custom-exp-rule").value = exp.rule_text || "";
  $("custom-exp-cadence").value = exp.cadence === "session" ? "session" : "daily";
  $("custom-exp-effort").value = exp.effort || exp.lift || "low";

  const vcfg = exp.variable_config || {};
  const isHealthVar = vcfg.source === "health";
  populateHealthVariablePicker("custom-exp-var-health-field", vcfg.health_field || "");
  $("custom-exp-var-source").value = isHealthVar ? "health" : "manual";
  if (isHealthVar) {
    const isRule = vcfg.type === "health_rule" || Boolean(vcfg.rule_op);
    $("custom-exp-var-health-mode").value = isRule ? "rule" : "continuous";
    if (vcfg.rule_op) $("custom-exp-var-rule-op").value = vcfg.rule_op;
    const rawRv = vcfg.rule_value;
    if (rawRv == null) {
      $("custom-exp-var-rule-val").value = "";
    } else if (vcfg.unit === "time") {
      $("custom-exp-var-rule-val").value = minutesToHHMM(rawRv);
    } else {
      $("custom-exp-var-rule-val").value = String(rawRv);
    }
  } else {
    const mType =
      vcfg.type === "number" ? "number" : vcfg.type === "timed" || exp.track_time ? "timed" : "binary";
    $("custom-exp-var-type").value = mType;
    $("custom-exp-var-unit").value = vcfg.unit && vcfg.unit !== "time" ? vcfg.unit : "";
  }

  const tmSpec = exp.outcome_config || exp.target_metric_spec || metricByKey(exp.target_metric);
  const selectedOutVal = exp.target_metric
    ? (state.metricsConfig || []).some((m) => m.key === exp.target_metric)
      ? exp.target_metric
      : `health:${exp.target_metric}`
    : "";
  populateManualOutcomePicker("custom-exp-metric", selectedOutVal);
  $("custom-exp-lag").value = Number(tmSpec?.lag_days ?? exp.impact?.target_lag_days ?? 0) >= 1 ? "1" : "0";

  syncCustomExpVariableUi();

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

  const cadence = $("custom-exp-cadence").value === "session" ? "session" : "daily";
  const varSrc = $("custom-exp-var-source")?.value || "manual";
  const effort = $("custom-exp-effort").value || "low";
  const targetDays = Number($("custom-exp-days").value) || 7;
  const lagDays = Number($("custom-exp-lag")?.value || "0") >= 1 ? 1 : 0;

  /** @type {Record<string, any>} */
  let variableConfig;
  if (varSrc === "health" && cadence === "daily") {
    const hfKey = $("custom-exp-var-health-field")?.value || "";
    const meta = (state.healthFieldsCatalog || []).find((f) => f.key === hfKey) || null;
    const mode = $("custom-exp-var-health-mode")?.value || "rule";
    const isTime = meta?.value_type === "time_min";
    const isBool = meta?.value_type === "boolean";
    if (mode === "rule" || isBool) {
      const op = $("custom-exp-var-rule-op")?.value || (isBool ? "bool_true" : "lte");
      const rawVal = $("custom-exp-var-rule-val")?.value.trim() || "";
      variableConfig = {
        label: meta?.label || title,
        source: "health",
        type: "health_rule",
        health_field: hfKey,
        rule_op: op,
        rule_value: rawVal || null,
        unit: meta?.unit || (isTime ? "time" : ""),
      };
    } else {
      variableConfig = {
        label: meta?.label || title,
        source: "health",
        type: isTime ? "health_time" : "health_number",
        health_field: hfKey,
        unit: meta?.unit || (isTime ? "time" : ""),
      };
    }
  } else if (cadence === "session") {
    variableConfig = { label: title, source: "manual", type: "session_toggle" };
  } else {
    const vtype = $("custom-exp-var-type")?.value || "binary";
    const vunit = $("custom-exp-var-unit")?.value.trim() || "";
    variableConfig = {
      label: title,
      source: "manual",
      type: vtype,
      unit: vtype === "number" ? vunit : vtype === "timed" ? "time" : "",
    };
  }

  const rawMetric = $("custom-exp-metric").value || "";
  let targetMetric = "";
  /** @type {Record<string, any> | null} */
  let outcomeConfig = null;
  if (rawMetric.startsWith("health:")) {
    const hk = rawMetric.slice(7);
    const hm = (state.healthFieldsCatalog || []).find((f) => f.key === hk) || null;
    targetMetric = hk;
    outcomeConfig = {
      key: hk,
      label: hm?.label || hk,
      type: "number",
      unit: hm?.unit || "",
      direction: hm?.good_dir || hm?.direction || "higher",
      lag_days: lagDays,
      source: "health",
      health_field: hk,
      step: hm?.step || 0.5,
      min_val: hm?.min_val ?? 0,
      max_val: hm?.max_val ?? 100,
      enabled: true,
    };
  } else if (rawMetric) {
    targetMetric = rawMetric;
    const existingM = (state.metricsConfig || []).find((m) => m.key === rawMetric);
    if (existingM) {
      outcomeConfig = { ...existingM, lag_days: lagDays, enabled: true };
    }
  }

  const trackTime =
    cadence === "daily" &&
    (variableConfig.type === "timed" || variableConfig.type === "health_time");

  /** @type {Record<string, any>} */
  const payload = {
    title,
    rule_text: ruleText,
    cadence,
    variable_config: variableConfig,
    target_metric: targetMetric,
    track_time: trackTime,
    effort,
    target_days: targetDays,
  };
  if (outcomeConfig) {
    payload.outcome_config = outcomeConfig;
  }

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

// ── HABITS-3: Chart-Linked Day & Session Inspector (Honest Backfill + Field Notes) ──

function findMetricReadingForDate(metricKey, targetDate) {
  const allSeries = state.dashboard?.analytics?.metric_series || [];
  const ms = allSeries.find((s) => s.key === metricKey);
  if (!ms) return null;
  const pt = (ms.points || []).find((p) => p.date === targetDate);
  if (!pt || pt.value == null) return null;
  return { value: Number(pt.value), source: pt.source || "manual" };
}

function findDailyLogForDate(targetDate) {
  const logs = state.dashboard?.recent_daily_logs || [];
  const hit = logs.find((l) => String(l.local_date || "").slice(0, 10) === targetDate);
  if (hit) return hit;
  const todayLog = state.dashboard?.today_log;
  if (todayLog && String(todayLog.local_date || "").slice(0, 10) === targetDate) return todayLog;
  return null;
}

function syncDayInspectorStatusButtons() {
  const cur = state.inspector.varStatus || "";
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#day-insp-status-row [data-insp-status]")
  )) {
    btn.setAttribute("aria-pressed", String(btn.dataset.inspStatus === cur));
  }
}

function syncSessionInspectorExposureUi() {
  const cur = state.inspector.sessionExposure || "with";
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#day-insp-sess-exp-row [data-sess-exposure]")
  )) {
    btn.setAttribute("aria-pressed", String(btn.dataset.sessExposure === cur));
  }
}

function renderDayInspectorContent() {
  const exp = experimentById(state.inspector.expId);
  if (!exp) return;

  const isSession = state.inspector.mode === "session" || exp.cadence === "session";
  const todayIso = localDateIso();
  const targetDate = state.inspector.date || todayIso;
  const metric = exp.target_metric_spec || metricByKey(exp.target_metric);
  const vcfg = exp.variable_config || {};

  $("day-insp-daily-pane").hidden = isSession;
  $("day-insp-session-pane").hidden = !isSession;
  $("day-insp-prev-btn").hidden = isSession && Boolean(state.inspector.sessionId);
  $("day-insp-next-btn").hidden = isSession && Boolean(state.inspector.sessionId);
  $("day-insp-next-btn").disabled = targetDate >= todayIso;

  const dateInput = $("day-insp-date-input");
  if (dateInput) {
    dateInput.max = todayIso;
    dateInput.value = targetDate;
  }

  $("day-insp-status-msg").textContent = "";

  if (isSession) {
    const sessions = exp.impact?.session_stats?.sessions || [];
    const existing = state.inspector.sessionId
      ? sessions.find((s) => s.id === state.inspector.sessionId) || null
      : null;

    $("day-insp-title").textContent = existing ? "Edit Session Note" : "Backfill Session";
    $("day-insp-sub").textContent = `${exp.title} · ${prettyShortDate(targetDate)}`;
    setBtnLabel($("day-insp-save-btn"), existing ? "Save Session" : "Log Session");

    state.inspector.sessionExposure = existing?.exposure === "without" ? "without" : state.inspector.sessionExposure || "with";
    syncSessionInspectorExposureUi();

    $("day-insp-sess-time").value = existing?.time_label || "";
    $("day-insp-sess-note").value = existing?.note || "";
    $("day-insp-sess-out-lbl").textContent = metric?.label || "Outcome";

    const scaleRow = $("day-insp-sess-scale-row");
    const numInp = $("day-insp-sess-outcome-num");
    if (metric?.type === "scale_1_3") {
      scaleRow.hidden = false;
      numInp.hidden = true;
      scaleRow.replaceChildren();
      const curVal =
        state.inspector.outcomeScale != null
          ? state.inspector.outcomeScale
          : existing?.outcome_num != null
            ? Math.round(Number(existing.outcome_num))
            : null;
      state.inspector.outcomeScale = curVal;
      for (const k of ["1", "2", "3"]) {
        const n = Number(k);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "seg-btn";
        btn.setAttribute("aria-pressed", String(curVal === n));
        btn.textContent = metric.options?.[k] || k;
        btn.addEventListener("click", () => {
          state.inspector.outcomeScale = n;
          for (const sib of scaleRow.querySelectorAll(".seg-btn")) {
            sib.setAttribute("aria-pressed", String(sib === btn));
          }
        });
        scaleRow.append(btn);
      }
    } else {
      scaleRow.hidden = true;
      numInp.hidden = false;
      numInp.step = String(metric?.step || "any");
      numInp.value = existing?.outcome_num != null ? String(existing.outcome_num) : "";
    }
    return;
  }

  // Daily Day Inspector
  const startIso = String(exp.start_date || "").slice(0, 10);
  const lagDays = Number(metric?.lag_days ?? exp.impact?.target_lag_days ?? 0);
  const pairedDate = shiftDate(targetDate, lagDays);
  const row = (exp.recent_checkins || []).find((r) => r.date === targetDate) || null;
  const isHealthVar = vcfg.source === "health";
  const isTimeVar = vcfg.type === "timed" || vcfg.type === "health_time" || Boolean(exp.track_time);
  const isNumVar = vcfg.type === "number" || vcfg.type === "health_number";

  const dayOffset = startIso
    ? Math.round((new Date(`${targetDate}T12:00:00`).getTime() - new Date(`${startIso}T12:00:00`).getTime()) / 86400000) + 1
    : 0;
  const phaseText =
    exp.status === "playbook"
      ? "Habit"
      : dayOffset >= 1
        ? `Trial Day ${dayOffset}`
        : "Pre-trial baseline";

  $("day-insp-title").textContent = prettyShortDate(targetDate);
  $("day-insp-sub").textContent = lagDays >= 1
    ? `${phaseText} · Paired with ${prettyShortDate(pairedDate)} morning`
    : `${phaseText} · ${exp.title}`;
  setBtnLabel($("day-insp-save-btn"), "Save Day");

  // Variable section
  $("day-insp-var-label").textContent = `Variable · ${vcfg.label || exp.title}`;
  const varSrcBadge = $("day-insp-var-src");
  const isHealthActive = isHealthVar && row?.source === "health" && !state.inspector.overrideVar;
  if (isHealthActive) {
    varSrcBadge.className = "badge badge-accent";
    varSrcBadge.textContent = "From Health";
  } else if (isHealthVar && row?.source === "manual") {
    varSrcBadge.className = "badge badge-warn";
    varSrcBadge.textContent = "Manual override";
  } else if (row) {
    varSrcBadge.className = "badge badge-ok";
    varSrcBadge.textContent = "Logged";
  } else {
    varSrcBadge.className = "badge badge-warn";
    varSrcBadge.textContent = "Unlogged";
  }

  const roBox = $("day-insp-var-health-ro");
  const editBox = $("day-insp-var-edit");
  if (isHealthActive) {
    roBox.hidden = false;
    editBox.hidden = true;
    $("day-insp-var-health-val").textContent =
      row?.display ||
      (row?.logged_time ? formatClock(row.logged_time) : row?.status || "On track");
  } else {
    roBox.hidden = true;
    editBox.hidden = false;
    if (!state.inspector.varStatus) {
      const rawSt = row?.status === "on_track" ? "done" : row?.status || "";
      state.inspector.varStatus = rawSt;
    }
    syncDayInspectorStatusButtons();

    const timeWrap = $("day-insp-time-wrap");
    const numWrap = $("day-insp-num-wrap");
    timeWrap.hidden = !isTimeVar;
    numWrap.hidden = !isNumVar;
    // Honest backfill: never prefill today's clock onto past dates!
    $("day-insp-time-input").value = row?.logged_time || "";
    $("day-insp-num-label").textContent = vcfg.unit ? `Value (${vcfg.unit})` : "Value";
    $("day-insp-num-input").value = row?.variable_num != null ? String(row.variable_num) : "";

    const revertRow = $("day-insp-var-revert-row");
    revertRow.hidden = !(isHealthVar && (row?.source === "manual" || state.inspector.overrideVar));
  }

  // Paired Outcome section
  const outSec = $("day-insp-outcome-section");
  if (metric && exp.target_metric) {
    outSec.hidden = false;
    const outReading = findMetricReadingForDate(metric.key, pairedDate);
    const outLabelPrefix = lagDays >= 1 ? `Next-AM Outcome · ${metric.label} (${prettyShortDate(pairedDate)})` : `Outcome · ${metric.label}`;
    $("day-insp-out-label").textContent = outLabelPrefix;

    const isHealthOut = metric.source === "health";
    const outIsFromHealth = isHealthOut && outReading?.source === "health" && !state.inspector.overrideOutcome;
    const outSrcBadge = $("day-insp-out-src");
    if (outIsFromHealth) {
      outSrcBadge.className = "badge badge-ok";
      outSrcBadge.textContent = "Health";
    } else if (isHealthOut && outReading?.source === "manual") {
      outSrcBadge.className = "badge badge-warn";
      outSrcBadge.textContent = "Manual override";
    } else if (outReading) {
      outSrcBadge.className = "badge";
      outSrcBadge.textContent = "Manual";
    } else {
      outSrcBadge.className = "badge";
      outSrcBadge.textContent = "Not logged";
    }

    const outRo = $("day-insp-out-health-ro");
    const outEdit = $("day-insp-out-edit");
    if (outIsFromHealth) {
      outRo.hidden = false;
      outEdit.hidden = true;
      $("day-insp-out-health-val").textContent = fmtMetricVal(outReading.value, metric);
    } else {
      outRo.hidden = true;
      outEdit.hidden = false;
      const scaleRow = $("day-insp-out-scale-row");
      const numWrap = $("day-insp-out-num-wrap");
      const numInp = $("day-insp-out-num-input");
      if (metric.type === "scale_1_3") {
        scaleRow.hidden = false;
        numWrap.hidden = true;
        scaleRow.replaceChildren();
        const curScale =
          state.inspector.outcomeScale != null
            ? state.inspector.outcomeScale
            : outReading
              ? Math.round(outReading.value)
              : null;
        state.inspector.outcomeScale = curScale;
        for (const k of ["1", "2", "3"]) {
          const n = Number(k);
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "seg-btn";
          btn.setAttribute("aria-pressed", String(curScale === n));
          btn.textContent = metric.options?.[k] || k;
          btn.addEventListener("click", () => {
            state.inspector.outcomeScale = state.inspector.outcomeScale === n ? null : n;
            for (const sib of scaleRow.querySelectorAll(".seg-btn")) {
              sib.setAttribute("aria-pressed", String(sib === btn && state.inspector.outcomeScale === n));
            }
          });
          scaleRow.append(btn);
        }
      } else {
        scaleRow.hidden = true;
        numWrap.hidden = false;
        numInp.step = String(metric.step || "any");
        numInp.value = outReading ? String(outReading.value) : "";
        $("day-insp-out-unit").textContent = metric.unit || "";
      }
      $("day-insp-out-revert-row").hidden = !(
        isHealthOut && (outReading?.source === "manual" || state.inspector.overrideOutcome)
      );
    }
  } else {
    outSec.hidden = true;
  }

  // Lab-notebook field note
  $("day-insp-note").value = row?.note || "";

  // Daily Check-In context for this date
  const dLog = findDailyLogForDate(targetDate);
  $("day-insp-daily-lbl").textContent = `Daily Check-In · ${prettyShortDate(targetDate)}`;
  const tagBox = $("day-insp-daily-tags");
  tagBox.replaceChildren();
  const tags = Array.isArray(dLog?.context_tags) ? dLog.context_tags : [];
  for (const slug of tags) {
    const pill = document.createElement("span");
    pill.className = "tag-pill";
    pill.textContent = tagLabelFor(slug);
    tagBox.append(pill);
  }
  const dNote = String(dLog?.note || "").trim();
  $("day-insp-daily-note").textContent =
    dNote || (tags.length ? "" : "No daily check-in recorded for this date.");
}

export function openDayInspector(expId, dateIso = "", { forceOverride = false } = {}) {
  const exp = experimentById(expId);
  if (!exp) return;
  const todayIso = localDateIso();
  const target = dateIso && dateIso <= todayIso ? dateIso : todayIso;
  state.inspector = {
    mode: "daily",
    expId,
    date: target,
    sessionId: "",
    overrideVar: Boolean(forceOverride),
    overrideOutcome: false,
    varStatus: "",
    outcomeScale: null,
    sessionExposure: "with",
  };
  renderDayInspectorContent();
  if (!$("day-inspector-dialog").open) {
    openDialog($("day-inspector-dialog"));
  }
}

export function openSessionInspector(expId, session = null, dateIso = "") {
  const exp = experimentById(expId);
  if (!exp) return;
  const todayIso = localDateIso();
  const target = session?.date || dateIso || todayIso;
  state.inspector = {
    mode: "session",
    expId,
    date: target,
    sessionId: session?.id || "",
    overrideVar: false,
    overrideOutcome: false,
    varStatus: "",
    outcomeScale: session?.outcome_num != null ? Math.round(Number(session.outcome_num)) : null,
    sessionExposure: session?.exposure === "without" ? "without" : "with",
  };
  renderDayInspectorContent();
  if (!$("day-inspector-dialog").open) {
    openDialog($("day-inspector-dialog"));
  }
}

function stepDayInspector(deltaDays) {
  const todayIso = localDateIso();
  const next = shiftDate(state.inspector.date || todayIso, deltaDays);
  if (next > todayIso) return;
  state.inspector.date = next;
  state.inspector.overrideVar = false;
  state.inspector.overrideOutcome = false;
  state.inspector.varStatus = "";
  state.inspector.outcomeScale = null;
  renderDayInspectorContent();
}

async function submitDayInspectorForm(e) {
  e.preventDefault();
  const exp = experimentById(state.inspector.expId);
  if (!exp) return;

  const saveBtn = $("day-insp-save-btn");
  if (saveBtn) saveBtn.disabled = true;

  try {
    const targetDate = $("day-insp-date-input")?.value || state.inspector.date || localDateIso();
    const metric = exp.target_metric_spec || metricByKey(exp.target_metric);

    if (state.inspector.mode === "session" || exp.cadence === "session") {
      const exposure = state.inspector.sessionExposure === "without" ? "without" : "with";
      const timeLabel = $("day-insp-sess-time")?.value.trim() || "";
      const note = $("day-insp-sess-note")?.value.trim() || "";
      const outVal =
        metric?.type === "scale_1_3"
          ? state.inspector.outcomeScale
          : $("day-insp-sess-outcome-num")?.value !== ""
            ? Number($("day-insp-sess-outcome-num").value)
            : null;
      if (outVal == null || Number.isNaN(Number(outVal))) {
        showToast("Pick or enter an outcome value first.", { tone: "warm" });
        return;
      }
      if (state.inspector.sessionId) {
        await apiJson(
          `/api/experiments/${encodeURIComponent(exp.id)}/sessions/${encodeURIComponent(state.inspector.sessionId)}`,
          {
            method: "PATCH",
            body: JSON.stringify({
              local_date: targetDate,
              time_label: timeLabel,
              exposure,
              outcome_num: Number(outVal),
              note,
            }),
          },
        );
        showToast("Updated session", { tone: "ok" });
      } else {
        await actions.logExperimentSession(exp.id, {
          exposure,
          outcomeNum: Number(outVal),
          note,
          metric,
          dateOverride: targetDate,
          timeOverride: timeLabel,
        });
      }
      closeDialog($("day-inspector-dialog"), "ok");
      await actions.loadDashboard();
      return;
    }

    // Daily Day Inspector save
    const vcfg = exp.variable_config || {};
    const isHealthVar = vcfg.source === "health";
    const row = (exp.recent_checkins || []).find((r) => r.date === targetDate) || null;
    const isHealthActive = isHealthVar && row?.source === "health" && !state.inspector.overrideVar;
    const note = $("day-insp-note")?.value.trim() || "";
    const timeVal = $("day-insp-time-input")?.value.trim() || "";
    const rawNumVal = $("day-insp-num-input")?.value.trim() || "";
    const numVal = rawNumVal !== "" && !Number.isNaN(Number(rawNumVal)) ? Number(rawNumVal) : null;

    if (state.inspector.varStatus === "clear") {
      await apiJson(
        `/api/experiments/${encodeURIComponent(exp.id)}/checkin/${encodeURIComponent(targetDate)}`,
        { method: "DELETE" },
      );
    } else if (!isHealthActive || note !== (row?.note || "")) {
      const nextStatus =
        state.inspector.varStatus ||
        (row?.status === "on_track" ? "done" : row?.status) ||
        (timeVal || numVal != null || note ? "done" : "");
      if (nextStatus) {
        /** @type {Record<string, any>} */
        const checkinPayload = {
          local_date: targetDate,
          status: nextStatus,
          logged_time: nextStatus === "skipped" ? "" : timeVal || (isHealthActive ? row?.logged_time || "" : ""),
          note,
        };
        if (nextStatus !== "skipped") {
          if (numVal != null) checkinPayload.variable_num = numVal;
          else if (isHealthActive && row?.variable_num != null) checkinPayload.variable_num = Number(row.variable_num);
        }
        await apiJson(`/api/experiments/${encodeURIComponent(exp.id)}/checkin`, {
          method: "PUT",
          body: JSON.stringify(checkinPayload),
        });
      }
    }

    // Save paired outcome if editable & modified
    if (metric && exp.target_metric) {
      const lagDays = Number(metric.lag_days ?? exp.impact?.target_lag_days ?? 0);
      const pairedDate = shiftDate(targetDate, lagDays);
      const existingOut = findMetricReadingForDate(metric.key, pairedDate);
      const outEditVisible = !$("day-insp-out-edit").hidden;
      if (outEditVisible) {
        const nextOutVal =
          metric.type === "scale_1_3"
            ? state.inspector.outcomeScale
            : $("day-insp-out-num-input")?.value.trim() !== ""
              ? Number($("day-insp-out-num-input").value)
              : null;
        if (
          nextOutVal != null &&
          !Number.isNaN(Number(nextOutVal)) &&
          (existingOut == null || Math.abs(Number(nextOutVal) - existingOut.value) > 0.001 || existingOut.source === "health")
        ) {
          await apiJson("/api/metric-values", {
            method: "POST",
            body: JSON.stringify({
              local_date: pairedDate,
              metric_key: metric.key,
              value_num: Number(nextOutVal),
              note: "",
              replace_day: true,
            }),
          });
        }
      }
    }

    state.inspector.overrideVar = false;
    state.inspector.overrideOutcome = false;
    state.inspector.varStatus = "";
    state.inspector.outcomeScale = null;
    await actions.loadDashboard();
    renderDayInspectorContent();
    $("day-insp-status-msg").textContent = `Saved ${prettyShortDate(targetDate)}`;
    showToast(`Saved ${prettyShortDate(targetDate)}`, { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Could not save day", { tone: "danger" });
  } finally {
    if (saveBtn) saveBtn.disabled = false;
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
  const isSession = exp.cadence === "session";
  const doneN = isSession ? Number(exp.session_count) || 0 : Number(exp.cycle_done) || 0;
  const elapsedN = Number(exp.elapsed_days) || 1;
  const targetN = Number(exp.target_days) || 7;
  const endTxt = exp.target_end_date ? ` · ends ${prettyShortDate(exp.target_end_date)}` : "";

  const line1 = document.createElement("div");
  line1.className = "tiny num";
  line1.textContent = isSession
    ? `${doneN} ${doneN === 1 ? "session" : "sessions"} across ${elapsedN} of ${targetN} days${endTxt}.`
    : `${doneN} done ${doneN === 1 ? "day" : "days"} across ${elapsedN} of ${targetN} ${targetN === 1 ? "day" : "days"}${endTxt}.`;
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
    line4.textContent = `Split: ${exp.impact.timing_insight.summary}`;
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
          ? "/#tab=experiments&checkin=1"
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
  // New Experiment modal: quick-start presets + Manual expand + Guided AI handoff
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#design-preset-chips [data-preset-hint]")
  )) {
    btn.addEventListener("click", () => {
      const hint = btn.dataset.presetHint || "";
      state.designModal.presetHint = state.designModal.presetHint === hint ? "" : hint;
      syncDesignPresetChips();
      const ta = $("design-goal-input");
      if (ta && state.designModal.presetHint && PRESET_STARTER_PROMPTS[hint]) {
        const cur = ta.value.trim();
        const isStarter = !cur || Object.values(PRESET_STARTER_PROMPTS).includes(cur);
        if (isStarter) ta.value = PRESET_STARTER_PROMPTS[hint];
      }
      focusIfFinePointer(ta);
    });
  }

  $("design-goal-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.isComposing && e.keyCode !== 229) {
      e.preventDefault();
      if (state.designModal.manualExpanded) $("design-exp-form")?.requestSubmit();
      else launchGuidedDesignerFromModal();
    }
  });
  $("design-mode-guided-btn")?.addEventListener("click", () => {
    setDesignManualExpanded(false);
  });
  $("design-toggle-manual-btn")?.addEventListener("click", () => {
    setDesignManualExpanded(true);
  });
  $("design-guided-btn")?.addEventListener("click", launchGuidedDesignerFromModal);
  $("design-exp-form")?.addEventListener("submit", submitManualNewExperiment);

  $("design-manual-cadence")?.addEventListener("change", syncManualVariableUi);
  $("design-manual-var-source")?.addEventListener("change", syncManualVariableUi);
  $("design-manual-var-type")?.addEventListener("change", syncManualVariableUi);
  $("design-manual-var-health-field")?.addEventListener("change", syncManualVariableUi);
  $("design-manual-var-health-mode")?.addEventListener("change", syncManualVariableUi);
  $("design-manual-var-rule-op")?.addEventListener("change", syncManualVariableUi);
  $("design-manual-outcome")?.addEventListener("change", syncManualOutcomeUi);
  $("design-custom-out-type")?.addEventListener("change", syncManualOutcomeUi);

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
      if (goalEl) goalEl.value = `Test whether "${typed}" actually moves my outcome metric.`;
    }
  });
  $("add-habit-form")?.addEventListener("submit", submitAddHabitForm);

  // Edit experiment / habit modal (unified Variable -> Outcome controls)
  $("custom-exp-cadence")?.addEventListener("change", syncCustomExpVariableUi);
  $("custom-exp-var-source")?.addEventListener("change", syncCustomExpVariableUi);
  $("custom-exp-var-type")?.addEventListener("change", syncCustomExpVariableUi);
  $("custom-exp-var-health-field")?.addEventListener("change", syncCustomExpVariableUi);
  $("custom-exp-var-health-mode")?.addEventListener("change", syncCustomExpVariableUi);
  $("custom-exp-var-rule-op")?.addEventListener("change", syncCustomExpVariableUi);
  $("custom-exp-metric")?.addEventListener("change", syncCustomExpOutcomeLag);
  $("custom-exp-days")?.addEventListener("change", () => {
    if (!state.editExpId && !state.createAsHabit) {
      const d = Number($("custom-exp-days").value) || 7;
      setBtnLabel($("custom-exp-submit-btn"), `Start ${d}-day test`);
    }
  });
  $("custom-exp-form")?.addEventListener("submit", submitCustomExpForm);

  // Day & Session Inspector modal
  $("day-insp-prev-btn")?.addEventListener("click", () => stepDayInspector(-1));
  $("day-insp-next-btn")?.addEventListener("click", () => stepDayInspector(1));
  $("day-insp-date-input")?.addEventListener("change", (ev) => {
    const next = ev.target.value;
    if (!next) return;
    state.inspector.date = next;
    state.inspector.overrideVar = false;
    state.inspector.overrideOutcome = false;
    state.inspector.varStatus = "";
    state.inspector.outcomeScale = null;
    renderDayInspectorContent();
  });
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#day-insp-status-row [data-insp-status]")
  )) {
    btn.addEventListener("click", () => {
      state.inspector.varStatus = btn.dataset.inspStatus || "";
      syncDayInspectorStatusButtons();
    });
  }
  $("day-insp-var-override-btn")?.addEventListener("click", () => {
    state.inspector.overrideVar = true;
    renderDayInspectorContent();
  });
  $("day-insp-var-revert-btn")?.addEventListener("click", async () => {
    const exp = experimentById(state.inspector.expId);
    if (!exp) return;
    try {
      await apiJson(
        `/api/experiments/${encodeURIComponent(exp.id)}/checkin/${encodeURIComponent(state.inspector.date)}`,
        { method: "DELETE" },
      );
      state.inspector.overrideVar = false;
      state.inspector.varStatus = "";
      await actions.loadDashboard();
      renderDayInspectorContent();
      showToast("Reverted to Health reading", { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Could not revert override", { tone: "danger" });
    }
  });
  $("day-insp-out-override-btn")?.addEventListener("click", () => {
    state.inspector.overrideOutcome = true;
    renderDayInspectorContent();
  });
  $("day-insp-out-revert-btn")?.addEventListener("click", async () => {
    const exp = experimentById(state.inspector.expId);
    const metric = exp?.target_metric_spec || metricByKey(exp?.target_metric);
    if (!exp || !metric) return;
    const lagDays = Number(metric.lag_days ?? exp.impact?.target_lag_days ?? 0);
    const pairedDate = shiftDate(state.inspector.date || localDateIso(), lagDays);
    try {
      await apiJson(
        `/api/metric-values/day/${encodeURIComponent(pairedDate)}/${encodeURIComponent(metric.key)}`,
        { method: "DELETE" },
      );
      state.inspector.overrideOutcome = false;
      state.inspector.outcomeScale = null;
      await actions.loadDashboard();
      renderDayInspectorContent();
      showToast("Reverted outcome to Health", { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Could not revert outcome", { tone: "danger" });
    }
  });
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#day-insp-sess-exp-row [data-sess-exposure]")
  )) {
    btn.addEventListener("click", () => {
      state.inspector.sessionExposure = btn.dataset.sessExposure === "without" ? "without" : "with";
      syncSessionInspectorExposureUi();
    });
  }
  $("day-inspector-form")?.addEventListener("submit", submitDayInspectorForm);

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
