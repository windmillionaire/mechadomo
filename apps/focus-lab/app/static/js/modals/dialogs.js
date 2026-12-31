import { attachAutofillPane, closeDialog, focusIfFinePointer, openDialog } from "toolbox-ui";
import { apiJson, buildTzMultipart } from "../api.js";
import { $, confirmAction, setBtnLabel, showToast } from "../dom.js";
import {
  FACET_SLOTS,
  buildMedPayloadFromDraft,
  buildOccurredAtIso,
  fmtDelta,
  fmtScore,
  localDateIso,
  medDisplayName,
  normalizeMedTypeForSelect,
  prettyShortDate,
  pulseMedEventsList,
} from "../format.js";
import {
  actions,
  activeMedications,
  facetSpec,
  facetSpecAt,
  refs,
  shouldShowMedsOnLog,
  state,
} from "../state.js";
import { renderMedControls } from "../views/med_controls.js";

// ── Edit Logged Pulse Modal ──────────────────────────────────────────────────

function renderEditPulseTagsRow() {
  const box = $("edit-pulse-tags-row");
  box.replaceChildren();
  for (const tag of state.userTags || []) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip-btn";
    b.dataset.value = tag.slug;
    b.setAttribute("aria-pressed", String(state.editPulseDraft.tags.includes(tag.slug)));
    b.textContent = tag.label;
    b.addEventListener("click", () => {
      const idx = state.editPulseDraft.tags.indexOf(tag.slug);
      if (idx >= 0) state.editPulseDraft.tags.splice(idx, 1);
      else state.editPulseDraft.tags.push(tag.slug);
      syncEditPulseUi();
    });
    box.append(b);
  }
}

function editPulseMedsList() {
  return [...activeMedications(), ...(state.editPulseDraft.extraMeds || [])];
}

function renderEditPulseMedControls() {
  renderMedControls({
    fallbackEl: $("edit-pulse-med-fallback"),
    rowsEl: $("edit-pulse-med-rows"),
    legendLabelEl: $("edit-pulse-med-legend-label"),
    hintEl: $("edit-active-med-hint"),
    medsList: editPulseMedsList(),
    draft: state.editPulseDraft,
    onChange: syncEditPulseUi,
    loggedStatusMap: null,
    isToday: false,
    idPrefix: "edit-pulse",
  });
}

function syncEditPulseUi() {
  for (const row of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#edit-pulse-form [data-epfield]"))) {
    const field = row.dataset.epfield;
    if (field === "med_event") continue;
    const cur = state.editPulseDraft[field];
    for (const btn of row.querySelectorAll("button")) {
      btn.setAttribute("aria-pressed", String(Number(btn.dataset.value) === cur));
    }
  }
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#edit-pulse-tags-row .chip-btn"))) {
    btn.setAttribute("aria-pressed", String(state.editPulseDraft.tags.includes(btn.dataset.value)));
  }
  renderEditPulseMedControls();
}

export function openEditPulseDialog(item) {
  state.editPulseId = item.id;
  const actives = activeMedications();
  const allMeds = state.medications || [];
  const medEventsMap = {};
  const extraMeds = [];
  let fallbackMedEvent = "";

  const existingEvents = pulseMedEventsList(item);
  if (!actives.length && existingEvents.length === 1 && !existingEvents[0].med_id && !existingEvents[0].med_name) {
    fallbackMedEvent = existingEvents[0].event;
  } else {
    existingEvents.forEach((ev, idx) => {
      let targetMed =
        (ev.med_id && actives.find((m) => m.id === ev.med_id)) ||
        (ev.med_name && actives.find((m) => medDisplayName(m).toLowerCase() === ev.med_name.toLowerCase()));
      if (!targetMed && !ev.med_id && !ev.med_name && actives.length === 1) {
        targetMed = actives[0];
      }
      if (targetMed) {
        medEventsMap[targetMed.id] = ev.event;
        return;
      }
      const pausedMed =
        (ev.med_id && allMeds.find((m) => m.id === ev.med_id)) ||
        (ev.med_name && allMeds.find((m) => medDisplayName(m).toLowerCase() === ev.med_name.toLowerCase()));
      if (pausedMed) {
        if (!extraMeds.some((m) => m.id === pausedMed.id)) {
          extraMeds.push({ ...pausedMed, _paused: true });
        }
        medEventsMap[pausedMed.id] = ev.event;
        return;
      }
      const syntheticId = `__legacy__:${idx}`;
      const inferredType =
        ev.med_type || (ev.event === "wearing_off" || ev.event === "crash" ? "stimulant" : "other");
      extraMeds.push({
        id: syntheticId,
        name: ev.med_name || "Medication",
        dose: "",
        med_type: inferredType,
        _historical: true,
        _unspecified: !ev.med_name,
      });
      medEventsMap[syntheticId] = ev.event;
    });
  }

  state.editPulseDraft = {
    focus: item.focus ?? null,
    mood: item.mood ?? null,
    energy: item.energy ?? null,
    med_event: fallbackMedEvent,
    med_events: medEventsMap,
    extraMeds,
    tags: [...(item.tags || [])],
  };
  state.editPulseOriginal = {
    local_date: item.local_date || "",
    time_label: item.time_label || "",
    occurred_at: item.occurred_at || "",
  };
  $("edit-pulse-date").value = item.local_date || state.selectedDate || localDateIso();
  $("edit-pulse-time").value = item.time_label || "";
  const actRow = $("edit-pulse-activity-row");
  const hasExistingActivity = Boolean(String(item.activity || "").trim());
  if (actRow) actRow.hidden = !hasExistingActivity;
  $("edit-pulse-activity").value = item.activity || "";
  $("edit-pulse-note").value = item.note || "";
  $("edit-pulse-med-rows").dataset.renderSig = "";

  const occAt = item.occurred_at || "";
  for (const slot of FACET_SLOTS) {
    const sp = facetSpecAt(slot, occAt);
    const grp = $(`edit-facet-group-${slot}`);
    const leg = $(`edit-facet-legend-${slot}`);
    if (grp) grp.hidden = !sp.enabled && item[slot] == null;
    if (leg) leg.textContent = sp.label;
    const row = document.querySelector(`#edit-pulse-form [data-epfield="${slot}"]`);
    if (row) {
      for (const btn of /** @type {NodeListOf<HTMLElement>} */ (row.querySelectorAll(".seg-btn"))) {
        btn.textContent = sp.options?.[btn.dataset.value] || btn.dataset.value;
      }
    }
  }
  const editMedFieldset = $("edit-pulse-med-fieldset");
  if (editMedFieldset) {
    editMedFieldset.hidden = !shouldShowMedsOnLog() && !existingEvents.length;
  }

  renderEditPulseTagsRow();
  syncEditPulseUi();
  openDialog($("edit-pulse-dialog"));
}

async function submitEditPulse(e) {
  e.preventDefault();
  if (!state.editPulseId) return;
  const localDate = $("edit-pulse-date").value || state.selectedDate;
  const timeLabel = $("edit-pulse-time").value || "";
  const orig = state.editPulseOriginal || {};
  const timingChanged = localDate !== (orig.local_date || "") || timeLabel !== (orig.time_label || "");
  const medPayload = buildMedPayloadFromDraft(state.editPulseDraft, editPulseMedsList());
  const body = {
    local_date: localDate,
    time_label: timeLabel,
    focus: state.editPulseDraft.focus,
    mood: state.editPulseDraft.mood,
    energy: state.editPulseDraft.energy,
    med_event: medPayload.med_event,
    med_id: medPayload.med_id,
    med_name: medPayload.med_name,
    med_events: medPayload.med_events,
    tags: [...state.editPulseDraft.tags],
    activity: $("edit-pulse-activity").value.trim(),
    note: $("edit-pulse-note").value.trim(),
  };
  if (timingChanged) {
    body.occurred_at = buildOccurredAtIso(localDate, timeLabel || "12:00");
  }
  $("edit-pulse-save-btn").disabled = true;
  try {
    await apiJson(`/api/pulses/${state.editPulseId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
    closeDialog($("edit-pulse-dialog"), "");
    state.selectedDate = localDate;
    state.timelineRangePulses = null;
    showToast("Entry updated", { tone: "ok" });
    await actions.loadDashboard();
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  } finally {
    $("edit-pulse-save-btn").disabled = false;
  }
}

// ── Create / Edit Experiment & Habit Modal ───────────────────────────────────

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
  $("custom-exp-title").textContent = "Custom experiment";
  clearDynamicExpDaysOption();
  $("custom-exp-form").reset();
  $("custom-exp-days").value = "7";
  $("custom-exp-days-row").hidden = false;
  $("save-idea-only-btn").hidden = false;
  setBtnLabel($("custom-exp-submit-btn"), "Start 7-day test");
  refs.entryAutofillControllers.exp?.reset();
  refs.entryAutofillControllers.exp?.open({ mode: "autofill" });
  focusIfFinePointer($("exp-autofill-text"));
}

export function openCreateHabitDialog() {
  state.editExpId = "";
  state.createAsHabit = true;
  $("custom-exp-title").textContent = "Add habit";
  clearDynamicExpDaysOption();
  $("custom-exp-form").reset();
  $("custom-exp-days").value = "7";
  $("custom-exp-days-row").hidden = true;
  $("save-idea-only-btn").hidden = true;
  setBtnLabel($("custom-exp-submit-btn"), "Save habit");
  refs.entryAutofillControllers.exp?.reset();
  refs.entryAutofillControllers.exp?.open({ mode: "autofill" });
  focusIfFinePointer($("exp-autofill-text"));
}

export function openEditExperimentDialog(exp) {
  state.editExpId = exp.id;
  state.createAsHabit = exp.status === "playbook";
  $("custom-exp-title").textContent = exp.status === "playbook" ? "Edit habit" : "Edit experiment";
  clearDynamicExpDaysOption();
  $("custom-exp-name").value = exp.title || "";
  $("custom-exp-rule").value = exp.rule_text || "";
  $("custom-exp-goal").value = exp.goal || "custom";
  $("custom-exp-effort").value = exp.effort || exp.lift || "low";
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
  $("save-idea-only-btn").hidden = true;
  setBtnLabel($("custom-exp-submit-btn"), "Save changes");
  refs.entryAutofillControllers.exp?.reset();
  refs.entryAutofillControllers.exp?.open({ mode: "manual" });
  focusIfFinePointer($("custom-exp-name"));
}

// ── Experiment Review Modal ──────────────────────────────────────────────────

function fmtBaselineSpan(startIso, endIso) {
  if (!startIso || !endIso) return "";
  return `${prettyShortDate(startIso)} – ${prettyShortDate(endIso)}`;
}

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

  const statsBox = $("verdict-stats-box");
  statsBox.replaceChildren();
  const line1 = document.createElement("div");
  line1.className = "tiny num";
  const doneN = Number(exp.cycle_done) || 0;
  const elapsedN = Number(exp.elapsed_days) || 1;
  const targetN = Number(exp.target_days) || 7;
  const endTxt = exp.target_end_date ? ` · ends ${prettyShortDate(exp.target_end_date)}` : "";
  line1.textContent = `${doneN} done ${doneN === 1 ? "day" : "days"} across ${elapsedN} of ${targetN} ${targetN === 1 ? "day" : "days"}${endTxt}.`;
  statsBox.append(line1);

  const imp = exp.impact;
  if (imp?.sufficient) {
    const isPreTrial = imp.baseline_mode === "pre_trial_7d";
    const metaRow = document.createElement("div");
    metaRow.className = "verdict-baseline-meta";

    const badge = document.createElement("span");
    badge.className = isPreTrial ? "badge badge-accent" : "badge";
    badge.textContent = isPreTrial ? "Matched pre-trial 7d" : "Non-done days baseline";
    metaRow.append(badge);

    const detail = document.createElement("span");
    detail.className = "tiny muted num";
    if (isPreTrial) {
      const spanTxt = fmtBaselineSpan(imp.baseline_start, imp.baseline_end);
      detail.textContent = `${imp.on_days}d done vs ${imp.off_days}d baseline${spanTxt ? ` (${spanTxt})` : ""}`;
    } else {
      detail.textContent = `${imp.on_days}d done vs ${imp.off_days}d other logged (pre-trial week had <2 logged days)`;
    }
    metaRow.append(detail);
    statsBox.append(metaRow);

    const metrics = document.createElement("div");
    metrics.className = "verdict-metrics-list num";
    for (const slot of FACET_SLOTS) {
      const sp = facetSpec(slot);
      if (!sp.enabled) continue;
      const onVal = imp[`${slot}_on`];
      const offVal = imp[`${slot}_off`];
      if (onVal == null && offVal == null) continue;

      const row = document.createElement("div");
      row.className = "verdict-metric-row tiny";
      const lbl = document.createElement("span");
      lbl.className = "verdict-metric-label";
      lbl.textContent = sp.label;

      const vals = document.createElement("span");
      vals.className = "verdict-metric-vals";
      vals.textContent = `${fmtScore(onVal)} vs ${fmtScore(offVal)}`;

      row.append(lbl, vals);
      if (onVal != null && offVal != null) {
        const delta = Math.round((onVal - offVal) * 100) / 100;
        const dEl = document.createElement("span");
        if (Math.abs(delta) < 0.1) {
          dEl.className = "tb-delta tb-delta-flat";
          dEl.textContent = "0.00";
        } else {
          dEl.className = delta > 0 ? "tb-delta tb-delta-pos" : "tb-delta tb-delta-neg";
          dEl.textContent = fmtDelta(delta);
        }
        row.append(dEl);
      }
      metrics.append(row);
    }
    if (metrics.childElementCount > 0) {
      statsBox.append(metrics);
    }
  } else if (imp) {
    const line2 = document.createElement("div");
    line2.className = "tiny muted num";
    line2.textContent = `Baseline comparison needs at least 2 done days and 2 baseline days (${imp.on_days || 0} done · ${imp.pre_trial_days || 0} pre-trial logged so far).`;
    statsBox.append(line2);
  }

  syncVerdictUi();
  openDialog($("verdict-dialog"));
}

async function handleExtendExperiment() {
  if (!state.verdictExpId) return;
  const btn = $("verdict-extend-btn");
  if (btn) btn.disabled = true;
  try {
    const res = await apiJson(`/api/experiments/${state.verdictExpId}/extend`, {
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
  for (const row of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#verdict-form [data-vfield]"))) {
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
  try {
    await apiJson(`/api/experiments/${state.verdictExpId}`, {
      method: "PATCH",
      body: JSON.stringify({
        status: state.verdictDraft.status,
        verdict_helped: state.verdictDraft.helped,
        verdict_effort: state.verdictDraft.effort,
        verdict_note: $("verdict-note").value.trim(),
      }),
    });
    closeDialog($("verdict-dialog"));
    showToast("Saved");
    await actions.loadDashboard();
  } catch (err) {
    showToast(err.message);
  }
}

// ── Add / Edit Medication Modal ──────────────────────────────────────────────

export function openAddMedDialog() {
  state.editMedId = "";
  $("med-form").reset();
  $("med-dialog-title").textContent = "Add medication or supplement";
  setBtnLabel($("med-submit-btn"), "Add medication");
  if ($("med-effective-date")) {
    $("med-effective-date").value = localDateIso();
    $("med-effective-date").max = localDateIso();
  }
  if ($("med-change-note")) $("med-change-note").value = "";
  refs.entryAutofillControllers.med?.reset();
  refs.entryAutofillControllers.med?.open({ mode: "autofill" });
  focusIfFinePointer($("med-autofill-text"));
}

export function openEditMedDialog(med) {
  state.editMedId = med.id;
  $("med-dialog-title").textContent = "Edit medication";
  setBtnLabel($("med-submit-btn"), "Save");
  $("med-name").value = med.name || "";
  $("med-dose").value = med.dose || "";
  $("med-type").value = normalizeMedTypeForSelect(med.med_type);
  $("med-notes").value = med.notes || "";
  if ($("med-effective-date")) {
    $("med-effective-date").value = localDateIso();
    $("med-effective-date").max = localDateIso();
  }
  if ($("med-change-note")) $("med-change-note").value = "";
  refs.entryAutofillControllers.med?.reset();
  refs.entryAutofillControllers.med?.open({ mode: "manual" });
  focusIfFinePointer($("med-name"));
}

async function submitMedForm(e) {
  e.preventDefault();
  const name = $("med-name").value.trim();
  if (!name) return;
  const payload = {
    name,
    dose: $("med-dose").value.trim(),
    med_type: $("med-type").value,
    notes: $("med-notes").value.trim(),
    effective_date: $("med-effective-date")?.value || "",
    change_note: $("med-change-note")?.value.trim() || "",
  };
  try {
    if (state.editMedId) {
      await apiJson(`/api/medications/${state.editMedId}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
      closeDialog($("med-dialog"));
      state.editMedId = "";
      showToast(`Updated "${name}"`, { tone: "ok" });
    } else {
      await apiJson("/api/medications", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      $("med-form").reset();
      closeDialog($("med-dialog"));
      showToast(`Added "${name}"`, { tone: "ok" });
    }
    await actions.loadDashboard();
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

// ── Reusable Scheduled Reminder Modal ────────────────────────────────────────

const REMINDER_TARGET_LABELS = {
  habit: "Habit",
  experiment: "Experiment",
  medication: "Medication",
  checkin: "Daily Check-In",
  custom: "Reminder",
};

function suggestReminderTime(title, body) {
  const txt = `${title || ""} ${body || ""}`;
  if (/\b(wake|waking|daylight|morning|breakfast|protein|am)\b/i.test(txt)) return "07:30";
  if (/\b(lunch|midday|noon)\b/i.test(txt)) return "12:00";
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
      txt.textContent = "Focus Lab notifications are currently paused in Settings.";
      openBtn.hidden = false;
      banner.hidden = false;
    }
  } catch {
    // Ignore offline or transient push check failures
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
      : effType === "experiment"
        ? "/#tab=lab"
        : effType === "checkin"
          ? "/#tab=log&checkin=1"
          : "/#tab=log");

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
  // Rename tag from Settings
  $("rename-tag-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const label = $("rename-tag-label").value.trim();
    if (!label || !state.renameTagSlug) return;
    try {
      await apiJson(`/api/tags/${encodeURIComponent(state.renameTagSlug)}`, {
        method: "PATCH",
        body: JSON.stringify({ label }),
      });
      closeDialog($("rename-tag-dialog"), "");
      state.renameTagSlug = "";
      showToast(`Renamed to "${label}"`, { tone: "ok" });
      await actions.loadDashboard();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  // Edit logged pulse modal taps
  for (const row of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#edit-pulse-form [data-epfield]"))) {
    const field = row.dataset.epfield;
    for (const btn of row.querySelectorAll("button")) {
      btn.addEventListener("click", () => {
        if (field === "med_event") {
          const v = btn.dataset.value;
          state.editPulseDraft.med_event = state.editPulseDraft.med_event === v ? "" : v;
        } else {
          const v = Number(btn.dataset.value);
          state.editPulseDraft[field] = state.editPulseDraft[field] === v ? null : v;
        }
        syncEditPulseUi();
      });
    }
  }
  $("edit-pulse-form").addEventListener("submit", submitEditPulse);

  // Unified Add / Edit medication modal
  $("med-form").addEventListener("submit", submitMedForm);
  $("med-dialog").addEventListener("close", () => {
    state.editMedId = "";
  });

  refs.entryAutofillControllers.med = attachAutofillPane($("med-dialog"), {
    endpoint: "/api/medications/extract",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => buildTzMultipart({ text, file, signal }),
    onExtracted: (res, { setStatus }) => {
      const fields = res?.extracted;
      if (!fields || typeof fields !== "object") return [];
      const touched = [];
      if (fields.name) {
        $("med-name").value = fields.name;
        touched.push($("med-name"));
      }
      if (fields.dose) {
        $("med-dose").value = fields.dose;
        touched.push($("med-dose"));
      }
      if (fields.med_type) {
        $("med-type").value = normalizeMedTypeForSelect(fields.med_type);
        touched.push($("med-type"));
      }
      if (fields.notes) {
        $("med-notes").value = fields.notes;
        touched.push($("med-notes"));
      }
      if (touched.length) {
        setStatus(
          `Autofilled ${touched.length} field${touched.length === 1 ? "" : "s"}${res.photo_purged ? " (image purged)" : ""} — review and save.`,
          { tone: "ok" },
        );
      }
      return touched;
    },
  });

  refs.entryAutofillControllers.exp = attachAutofillPane($("custom-exp-dialog"), {
    endpoint: "/api/experiments/extract",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) =>
      buildTzMultipart({
        text,
        file,
        signal,
        extra: { mode: state.createAsHabit ? "habit" : "experiment" },
      }),
    onExtracted: (res, { setStatus }) => {
      const ex = res?.extracted;
      if (!ex || typeof ex !== "object") return [];
      const touched = [];
      if (ex.name) {
        $("custom-exp-name").value = ex.name;
        touched.push($("custom-exp-name"));
      }
      if (ex.rule) {
        $("custom-exp-rule").value = ex.rule;
        touched.push($("custom-exp-rule"));
      }
      if (ex.area && $("custom-exp-goal").querySelector(`option[value="${ex.area}"]`)) {
        $("custom-exp-goal").value = ex.area;
        touched.push($("custom-exp-goal"));
      }
      if (ex.effort && $("custom-exp-effort").querySelector(`option[value="${ex.effort}"]`)) {
        $("custom-exp-effort").value = ex.effort;
        touched.push($("custom-exp-effort"));
      }
      if (ex.trial_days && !$("custom-exp-days-row").hidden) {
        const td = String(ex.trial_days);
        if ([...$("custom-exp-days").options].some((o) => o.value === td)) {
          $("custom-exp-days").value = td;
          touched.push($("custom-exp-days"));
          if (!state.editExpId && !state.createAsHabit) {
            setBtnLabel($("custom-exp-submit-btn"), `Start ${td}-day test`);
          }
        }
      }
      if (touched.length) {
        setStatus(
          `Autofilled ${touched.length} field${touched.length === 1 ? "" : "s"}${res.photo_purged ? " (image purged)" : ""} — review and save.`,
          { tone: "ok" },
        );
      }
      return touched;
    },
  });

  $("custom-exp-dialog").addEventListener("close", () => {
    state.editExpId = "";
    state.createAsHabit = false;
  });
  $("custom-exp-days").addEventListener("change", () => {
    if (!state.editExpId && !state.createAsHabit) {
      const days = Number($("custom-exp-days").value) || 7;
      setBtnLabel($("custom-exp-submit-btn"), `Start ${days}-day test`);
    }
  });
  $("save-idea-only-btn").addEventListener("click", async () => {
    const title = $("custom-exp-name").value.trim();
    if (!title) {
      $("custom-exp-name").focus();
      return;
    }
    try {
      await apiJson("/api/catalog/ideas", {
        method: "POST",
        body: JSON.stringify({
          title,
          rule_text: $("custom-exp-rule").value.trim() || title,
          goal: $("custom-exp-goal").value,
          effort: $("custom-exp-effort").value,
          target_days: Number($("custom-exp-days").value) || 7,
        }),
      });
      closeDialog($("custom-exp-dialog"), "");
      state.fullCatalogLoaded = false;
      showToast(`Saved "${title}"`, { tone: "ok" });
      await actions.dealLabCards(false);
      if ($("full-catalog-details").open) await actions.loadFullCatalog();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });
  $("custom-exp-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = $("custom-exp-name").value.trim();
    if (!title) return;
    const targetDays = Number($("custom-exp-days").value) || 7;
    try {
      if (state.editExpId) {
        await apiJson(`/api/experiments/${state.editExpId}`, {
          method: "PATCH",
          body: JSON.stringify({
            title,
            rule_text: $("custom-exp-rule").value.trim() || title,
            goal: $("custom-exp-goal").value,
            effort: $("custom-exp-effort").value,
            target_days: targetDays,
          }),
        });
        closeDialog($("custom-exp-dialog"), "");
        state.editExpId = "";
        showToast(`Updated "${title}"`, { tone: "ok" });
        await actions.loadDashboard();
        return;
      }
      const creatingHabit = state.createAsHabit;
      await apiJson("/api/experiments", {
        method: "POST",
        body: JSON.stringify({
          title,
          rule_text: $("custom-exp-rule").value.trim() || title,
          goal: $("custom-exp-goal").value,
          effort: $("custom-exp-effort").value,
          status: creatingHabit ? "playbook" : "active",
          start_date: localDateIso(),
          target_days: targetDays,
        }),
      });
      closeDialog($("custom-exp-dialog"), "");
      showToast(creatingHabit ? `Added habit "${title}"` : `Started "${title}"`, { tone: "ok" });
      await actions.loadDashboard();
      actions.switchTab(creatingHabit ? "habits" : "lab");
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  // Review modal taps
  for (const row of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#verdict-form [data-vfield]"))) {
    const field = row.dataset.vfield;
    for (const btn of /** @type {NodeListOf<HTMLElement>} */ (row.querySelectorAll(".seg-btn"))) {
      btn.addEventListener("click", () => {
        state.verdictDraft[field] = btn.dataset.value;
        syncVerdictUi();
      });
    }
  }
  $("verdict-form").addEventListener("submit", submitVerdict);
  $("verdict-extend-btn")?.addEventListener("click", handleExtendExperiment);

  // Reusable Scheduled Reminder modal
  $("reminder-form")?.addEventListener("submit", submitReminderForm);
  $("reminder-delete-btn")?.addEventListener("click", deleteActiveReminder);
  $("reminder-ask-ai-btn")?.addEventListener("click", askAdvisorForReminderPlan);
  $("reminder-open-settings-btn")?.addEventListener("click", () => {
    closeDialog($("reminder-dialog"), "");
    actions.openSettingsModal({ tab: "app" });
  });
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#reminder-dialog [data-rem-preset]")
  )) {
    btn.addEventListener("click", () => {
      const p = btn.dataset.remPreset;
      if (p === "daily") state.reminderDraft.daysOfWeek = [];
      else if (p === "weekdays") state.reminderDraft.daysOfWeek = [1, 2, 3, 4, 5];
      else if (p === "weekends") state.reminderDraft.daysOfWeek = [0, 6];
      syncReminderDaysUi();
    });
  }
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#reminder-days-grid .reminder-day-btn")
  )) {
    btn.addEventListener("click", () => {
      const d = Number(btn.dataset.remDay);
      const cur =
        state.reminderDraft.daysOfWeek.length === 0
          ? new Set([0, 1, 2, 3, 4, 5, 6])
          : new Set(state.reminderDraft.daysOfWeek);
      if (cur.has(d)) {
        if (cur.size > 1) cur.delete(d);
      } else {
        cur.add(d);
      }
      state.reminderDraft.daysOfWeek = cur.size === 7 ? [] : [...cur].sort((a, b) => a - b);
      syncReminderDaysUi();
    });
  }
}
