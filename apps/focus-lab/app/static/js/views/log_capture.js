import { closeDialog, flashAutofilled, makeUiIcon, openDialog, scrollIntoViewSafe } from "toolbox-ui";
import { apiJson } from "../api.js";
import { $, setBtnLabel, showToast } from "../dom.js";
import {
  buildOccurredAtIso,
  detectClientTimezone,
  formatClock,
  humanDateLabel,
  localDateIso,
  localTimeHHMM,
  medDisplayName,
  prettyShortDate,
} from "../format.js";
import {
  buildPendingCheckinMap,
  enqueueOfflineAction,
  removeOfflineActions,
  updateOfflineBadge,
} from "../offline.js";
import {
  actions,
  activeMedications,
  state,
  tagLabelFor,
} from "../state.js";
import {
  loggedMedStatusForDate,
  lookupLoggedMedStatus,
  renderPulseMedControls,
} from "./med_controls.js";

export function renderDailyCheckinButton() {
  const lbl = $("daily-checkin-btn-label");
  const btn = $("open-daily-checkin-btn");
  if (!lbl || !btn) return;
  const log = state.dashboard?.today_log;
  const tagCount = Array.isArray(log?.context_tags) ? log.context_tags.length : 0;
  const hasNote = Boolean(String(log?.note || "").trim());
  if (tagCount > 0) {
    lbl.textContent = `Check-In · ${tagCount} ${tagCount === 1 ? "tag" : "tags"}`;
  } else if (hasNote) {
    lbl.textContent = "Check-In · Saved";
  } else {
    lbl.textContent = "Daily Check-In";
  }
}

export function renderLogTab() {
  const headingText = humanDateLabel(state.selectedDate);
  const sumTitle = $("timeline-summary-title");
  if (sumTitle) sumTitle.textContent = headingText;
  renderDailyCheckinButton();
  if ($("daily-checkin-dialog")?.open) {
    renderDailyCheckinHabits();
  }
  actions.renderDayArc();
  actions.renderTodayMoments();
  renderPulseMedControls();
}

export async function toggleExperimentCheckin(expId, nextStatus, targetDate = state.selectedDate) {
  const owner = state.user?.id || "";
  const day = targetDate || state.selectedDate || localDateIso();
  const payload = {
    experiment_id: expId,
    local_date: day,
    status: nextStatus,
  };
  try {
    if (nextStatus === "clear") {
      await apiJson(`/api/experiments/${expId}/checkin/${encodeURIComponent(day)}`, {
        headers: actions.queueOwnerHeaders(owner),
        method: "DELETE",
      });
    } else {
      await apiJson(`/api/experiments/${expId}/checkin`, {
        headers: actions.queueOwnerHeaders(owner),
        method: "PUT",
        body: JSON.stringify({ local_date: day, status: nextStatus }),
      });
    }
    await actions.loadDashboard();
  } catch {
    await enqueueOfflineAction("experiment_checkin", payload, `chk_${expId}_${day}`, owner);
    state.offlineMode = true;
    await updateOfflineBadge();
    actions.updateTabBadges();
    actions.renderLabActiveExperiments();
    actions.renderHabitsTab();
    showToast("Saved offline — will sync when online.", { tone: "warm" });
  }
}

export function setPulseNoteOpen(open) {
  state.pulseDraft.noteOpen = Boolean(open);
  const wrap = $("pulse-note-wrap");
  const btn = $("pulse-note-toggle-btn");
  if (wrap) wrap.hidden = !state.pulseDraft.noteOpen;
  if (btn) {
    btn.setAttribute("aria-expanded", String(state.pulseDraft.noteOpen));
    const hasNote = Boolean($("pulse-note")?.value.trim());
    if (state.pulseDraft.noteOpen) {
      setBtnLabel(btn, "Hide note");
    } else if (hasNote) {
      setBtnLabel(btn, "Note added", { icon: "check" });
    } else {
      setBtnLabel(btn, "Note", { icon: "plus" });
    }
  }
}

export function setPulseCustomTimeOpen(open) {
  state.pulseDraft.customTimeOpen = Boolean(open);
  const fields = $("pulse-time-fields");
  const btn = $("pulse-time-toggle-btn");
  if (fields) fields.hidden = !state.pulseDraft.customTimeOpen;
  if (btn) btn.setAttribute("aria-expanded", String(state.pulseDraft.customTimeOpen));
  if (state.pulseDraft.customTimeOpen) {
    if (!$("pulse-custom-date").value) $("pulse-custom-date").value = state.selectedDate || localDateIso();
    if (!$("pulse-custom-time").value) $("pulse-custom-time").value = localTimeHHMM();
    if (btn) btn.textContent = `${$("pulse-custom-date").value} ${formatClock($("pulse-custom-time").value) || ""}`.trim();
  } else {
    state.selectedArcBackfillHour = null;
    if ($("pulse-custom-date")) $("pulse-custom-date").value = "";
    if ($("pulse-custom-time")) $("pulse-custom-time").value = "";
    if (btn) btn.textContent = "Different time?";
  }
}

export function openBackfillForHour(dateIso, hourInt) {
  const safeHour = Math.max(0, Math.min(23, Number(hourInt) || 0));
  const hhmm = `${String(safeHour).padStart(2, "0")}:00`;
  state.selectedArcBackfillHour = safeHour;
  state.selectedArcPulseId = "";
  setPulseCustomTimeOpen(true);
  if ($("pulse-custom-date")) $("pulse-custom-date").value = dateIso || state.selectedDate || localDateIso();
  if ($("pulse-custom-time")) $("pulse-custom-time").value = hhmm;
  syncPulseFormUi();
  const fields = $("pulse-time-fields");
  if (fields) flashAutofilled([fields]);
  actions.renderDayArc();
  actions.renderTodayMoments();
  const form = $("pulse-form");
  if (form) scrollIntoViewSafe(form, { behavior: "smooth", block: "nearest" });
}

export function cancelArcBackfill() {
  state.selectedArcBackfillHour = null;
  setPulseCustomTimeOpen(false);
  syncPulseFormUi();
  actions.renderDayArc();
}

function hasPulseContentInput() {
  return (
    state.pulseDraft.focus != null ||
    state.pulseDraft.mood != null ||
    state.pulseDraft.energy != null ||
    Boolean($("pulse-note")?.value.trim())
  );
}

function hasPulseInput() {
  return hasPulseContentInput() || state.pulseDraft.customTimeOpen;
}

export function syncPulseFormUi() {
  for (const row of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#pulse-form [data-pfield]"))) {
    const field = row.dataset.pfield;
    const cur = state.pulseDraft[field];
    for (const btn of row.querySelectorAll("button")) {
      btn.setAttribute("aria-pressed", String(Number(btn.dataset.value) === cur));
    }
  }
  if (state.pulseDraft.customTimeOpen) {
    const dVal = $("pulse-custom-date").value || localDateIso();
    const tVal = $("pulse-custom-time").value || localTimeHHMM();
    $("pulse-time-toggle-btn").textContent = `${dVal} ${formatClock(tVal)}`.trim();
  }
  const noteBtn = $("pulse-note-toggle-btn");
  if (noteBtn && !state.pulseDraft.noteOpen) {
    if ($("pulse-note")?.value.trim()) {
      setBtnLabel(noteBtn, "Note added", { icon: "check" });
    } else {
      setBtnLabel(noteBtn, "Note", { icon: "plus" });
    }
  }
  $("pulse-clear-btn").hidden = !hasPulseInput();
}

async function quickSubmitPulseWithUndo(payload, toastLabel) {
  const owner = state.user?.id || "";
  try {
    const res = await apiJson("/api/pulses", {
      method: "POST",
      headers: actions.queueOwnerHeaders(owner),
      body: JSON.stringify(payload),
    });
    const createdId = res.pulse?.id || "";
    state.selectedDate = payload.local_date;
    state.timelineRangePulses = null;
    state.labDealt = [];
    await actions.loadDashboard();
    showToast(toastLabel, {
      tone: "ok",
      durationMs: 5000,
      onUndo: createdId
        ? async () => {
            try {
              await apiJson(`/api/pulses/${createdId}`, {
                method: "DELETE",
                keepalive: true,
              });
              state.timelineRangePulses = null;
              state.labDealt = [];
              await actions.loadDashboard();
              showToast("Undid medication log");
            } catch (err) {
              showToast(err.message || "Failed to undo", { tone: "danger" });
            }
          }
        : null,
    });
  } catch (err) {
    if (err.status === 400) {
      showToast(err.message, { tone: "danger" });
      return;
    }
    const offlinePayload = {
      ...payload,
      occurred_at: payload.occurred_at || new Date().toISOString(),
    };
    await enqueueOfflineAction("pulse", offlinePayload, payload.client_id, owner);
    state.offlineMode = true;
    state.selectedDate = payload.local_date;
    await updateOfflineBadge();
    renderLogTab();
    showToast(`${toastLabel} (queued offline)`, {
      tone: "warm",
      durationMs: 5000,
      onUndo: async () => {
        await removeOfflineActions([payload.client_id], owner);
        await updateOfflineBadge();
        renderLogTab();
        showToast("Removed queued entry");
      },
    });
  }
}

export async function quickLogMedEvent(med, eventKind) {
  const chosenDate = state.selectedDate || localDateIso();
  const chosenTime = localTimeHHMM();
  const isBackdated = chosenDate !== localDateIso();
  const disp = med ? medDisplayName(med) : "";
  const medEventObj = med
    ? {
        med_id: med.id,
        med_name: disp,
        med_type: med.med_type || "",
        event: eventKind,
      }
    : {
        med_id: "",
        med_name: "",
        med_type: "",
        event: eventKind,
      };

  const payload = {
    local_date: chosenDate,
    time_label: chosenTime,
    tz: detectClientTimezone(),
    focus: null,
    mood: null,
    energy: null,
    med_event: eventKind,
    med_id: medEventObj.med_id,
    med_name: medEventObj.med_name,
    med_events: [medEventObj],
    tags: [],
    activity: "",
    note: "",
    client_id: `pls_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
  };
  if (isBackdated) {
    payload.occurred_at = buildOccurredAtIso(chosenDate, chosenTime);
  }

  let toastLabel = "Logged medication";
  if (eventKind === "took_med") {
    toastLabel = disp ? `Took ${disp}` : "Logged medication";
  } else if (eventKind === "no_med") {
    toastLabel = disp ? `Skipped ${disp}` : "Marked no med";
  } else if (eventKind === "wearing_off") {
    toastLabel = disp ? `${disp} wearing off` : "Logged wearing off";
  } else if (eventKind === "crash") {
    toastLabel = disp ? `${disp} crash` : "Logged crash";
  }

  await quickSubmitPulseWithUndo(payload, toastLabel);
}

async function handleTookAllMeds() {
  const chosenDate = state.selectedDate || localDateIso();
  const loggedMap = loggedMedStatusForDate(chosenDate);
  const actives = activeMedications();
  const unlogged = actives.filter((m) => lookupLoggedMedStatus(loggedMap, m)?.event !== "took_med");
  if (unlogged.length < 2) return;

  const chosenTime = localTimeHHMM();
  const isBackdated = chosenDate !== localDateIso();
  const medEvents = unlogged.map((m) => ({
    med_id: m.id,
    med_name: medDisplayName(m),
    med_type: m.med_type || "",
    event: "took_med",
  }));
  const primary = medEvents.find((e) => e.med_type === "stimulant") || medEvents[0];
  const payload = {
    local_date: chosenDate,
    time_label: chosenTime,
    tz: detectClientTimezone(),
    focus: null,
    mood: null,
    energy: null,
    med_event: primary.event,
    med_id: primary.med_id,
    med_name: primary.med_name,
    med_events: medEvents,
    tags: [],
    activity: "",
    note: "",
    client_id: `pls_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
  };
  if (isBackdated) {
    payload.occurred_at = buildOccurredAtIso(chosenDate, chosenTime);
  }
  const namesText = unlogged.map(medDisplayName).join(" + ");
  await quickSubmitPulseWithUndo(payload, `Took ${namesText}`);
}

export function resetPulseForm() {
  state.selectedArcBackfillHour = null;
  state.pulseDraft = {
    focus: null,
    mood: null,
    energy: null,
    noteOpen: false,
    customTimeOpen: false,
  };
  if ($("pulse-note")) $("pulse-note").value = "";
  setPulseNoteOpen(false);
  setPulseCustomTimeOpen(false);
  syncPulseFormUi();
}

async function submitPulse(e) {
  const owner = state.user?.id || "";
  e.preventDefault();
  const note = ($("pulse-note")?.value || "").trim();

  const useCustomTime = state.pulseDraft.customTimeOpen;
  const chosenDate = useCustomTime && $("pulse-custom-date").value ? $("pulse-custom-date").value : localDateIso();
  const chosenTime = useCustomTime && $("pulse-custom-time").value ? $("pulse-custom-time").value : localTimeHHMM();

  const payload = {
    local_date: chosenDate,
    time_label: chosenTime,
    tz: detectClientTimezone(),
    focus: state.pulseDraft.focus,
    mood: state.pulseDraft.mood,
    energy: state.pulseDraft.energy,
    med_event: "",
    med_id: "",
    med_name: "",
    med_events: [],
    tags: [],
    activity: "",
    note,
    client_id: `pls_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
  };
  if (useCustomTime) {
    payload.occurred_at = buildOccurredAtIso(chosenDate, chosenTime);
  }

  if (
    payload.focus == null &&
    payload.mood == null &&
    payload.energy == null &&
    !payload.note
  ) {
    showToast("Tap at least one rating or add a note.", { tone: "warm" });
    return;
  }

  const submitBtn = $("pulse-submit-btn");
  submitBtn.disabled = true;
  try {
    const res = await apiJson("/api/pulses", {
      method: "POST",
      headers: actions.queueOwnerHeaders(owner),
      body: JSON.stringify(payload),
    });
    const createdId = res.pulse?.id || "";
    resetPulseForm();
    state.selectedDate = chosenDate;
    state.timelineRangePulses = null;
    state.labDealt = [];
    $("capture-status").textContent = `Recorded ${formatClock(payload.time_label)}`;
    setBtnLabel(submitBtn, "Saved", { icon: "check" });
    setTimeout(() => {
      setBtnLabel(submitBtn, "Record");
      if ($("capture-status").textContent.startsWith("Recorded")) $("capture-status").textContent = "";
    }, 1400);
    await actions.loadDashboard();
    showToast("Recorded", {
      tone: "ok",
      durationMs: 5000,
      onUndo: createdId
        ? async () => {
            try {
              await apiJson(`/api/pulses/${createdId}`, {
                method: "DELETE",
                keepalive: true,
              });
              state.timelineRangePulses = null;
              state.labDealt = [];
              await actions.loadDashboard();
              showToast("Undid entry");
            } catch (err) {
              showToast(err.message || "Failed to undo entry", { tone: "danger" });
            }
          }
        : null,
    });
  } catch (err) {
    if (err.status === 400) {
      showToast(err.message, { tone: "danger" });
      return;
    }
    const offlinePayload = {
      ...payload,
      occurred_at: payload.occurred_at || new Date().toISOString(),
    };
    await enqueueOfflineAction("pulse", offlinePayload, payload.client_id, owner);
    state.offlineMode = true;
    state.selectedDate = chosenDate;
    resetPulseForm();
    $("capture-status").textContent = "Queued offline";
    await updateOfflineBadge();
    renderLogTab();
    showToast("Saved offline — will sync later.", {
      tone: "warm",
      durationMs: 5000,
      onUndo: async () => {
        await removeOfflineActions([payload.client_id], owner);
        await updateOfflineBadge();
        renderLogTab();
        showToast("Removed queued entry");
      },
    });
  } finally {
    submitBtn.disabled = false;
  }
}

// ── Daily Check-In Modal (Freeform Text + Fast AI Tag Matching) ──────────────

function setDailyCheckinStatus(text = "", tone = "") {
  const el = $("daily-checkin-status");
  if (!el) return;
  el.textContent = text;
  el.hidden = !text;
  el.className = `daily-checkin-status tiny${tone === "ok" ? " is-ok" : tone === "warm" ? " is-warm" : " muted"}`;
}

async function persistDailyCheckinTags(nextTags) {
  const targetDate = state.dailyCheckin.date || state.selectedDate || localDateIso();
  const noteVal = ($("daily-checkin-text")?.value ?? state.dailyCheckin.note ?? "").trim();
  const tagBySlug = new Map((state.userTags || []).map((t) => [t.slug, t]));
  const feelTags = nextTags.filter((slug) => tagBySlug.get(slug)?.category === "feel");
  try {
    await apiJson(`/api/daily/${encodeURIComponent(targetDate)}`, {
      method: "PUT",
      body: JSON.stringify({
        note: noteVal,
        context_tags: nextTags,
        med_feel_tags: feelTags,
      }),
    });
    state.dailyCheckin.note = noteVal;
    state.dailyCheckin.tags = [...nextTags];
    await actions.loadDashboard();
  } catch (err) {
    showToast(err.message || "Could not update check-in tags", { tone: "danger" });
  }
}

function renderDailyCheckinTags({ flashNewSlugs = [] } = {}) {
  const box = $("daily-checkin-tags");
  const pickerWrap = $("daily-checkin-tag-picker");
  const pickerBox = $("daily-checkin-picker-chips");
  const toggleBtn = $("daily-checkin-picker-toggle");
  if (!box) return;

  box.replaceChildren();
  const currentTags = state.dailyCheckin.tags || [];
  const flashSet = new Set(flashNewSlugs);
  const toFlash = [];

  if (!currentTags.length) {
    const empty = document.createElement("span");
    empty.className = "muted tiny";
    empty.textContent = "Write a quick recap above to auto-match tags, or add one manually.";
    box.append(empty);
  } else {
    for (const slug of currentTags) {
      const pill = document.createElement("span");
      pill.className = "removable-chip";
      const lbl = document.createElement("span");
      lbl.className = "checkin-chip-label";
      lbl.textContent = tagLabelFor(slug);
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "btn-chip-close btn-icon-danger chip-x";
      rm.ariaLabel = `Remove tag ${tagLabelFor(slug)}`;
      rm.append(makeUiIcon("close", "ui-icon-sm"));
      rm.addEventListener("click", async () => {
        const next = (state.dailyCheckin.tags || []).filter((s) => s !== slug);
        state.dailyCheckin.tags = next;
        renderDailyCheckinTags();
        await persistDailyCheckinTags(next);
      });
      pill.append(lbl, rm);
      box.append(pill);
      if (flashSet.has(slug)) toFlash.push(pill);
    }
  }

  if (toFlash.length) flashAutofilled(toFlash);

  if (toggleBtn) {
    toggleBtn.setAttribute("aria-expanded", String(Boolean(state.dailyCheckin.pickerOpen)));
    setBtnLabel(toggleBtn, state.dailyCheckin.pickerOpen ? "Hide tags" : "Add tag", {
      icon: state.dailyCheckin.pickerOpen ? "" : "plus",
    });
  }
  if (pickerWrap && pickerBox) {
    pickerWrap.hidden = !state.dailyCheckin.pickerOpen;
    pickerBox.replaceChildren();
    if (state.dailyCheckin.pickerOpen) {
      const chosen = new Set(currentTags);
      const remaining = (state.userTags || []).filter(
        (t) => !state.pendingDeletes.tags.has(t.slug) && !chosen.has(t.slug),
      );
      if (!remaining.length) {
        const none = document.createElement("span");
        none.className = "muted tiny";
        none.textContent = "All tags already added.";
        pickerBox.append(none);
      } else {
        for (const tag of remaining) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "chip-btn chip-btn-xs";
          btn.textContent = tag.label;
          btn.addEventListener("click", async () => {
            const next = [...(state.dailyCheckin.tags || []), tag.slug];
            state.dailyCheckin.tags = next;
            renderDailyCheckinTags({ flashNewSlugs: [tag.slug] });
            await persistDailyCheckinTags(next);
          });
          pickerBox.append(btn);
        }
      }
    }
  }
}

function unremindedHabits() {
  const exps = state.dashboard?.analytics?.experiments || [];
  const activeReminderTargets = new Set(
    (state.reminders || [])
      .filter((r) => r.enabled && r.target_id)
      .map((r) => r.target_id),
  );
  return exps.filter((e) => e.status === "playbook" && !activeReminderTargets.has(e.id));
}

function habitStatusForDate(habit, dateIso, pendingCheckins) {
  const queued = pendingCheckins.get(`${habit.id}:${dateIso}`);
  if (queued !== undefined) return queued === "clear" ? "" : queued;
  if (dateIso === localDateIso()) return habit.today_status || "";
  const match = (habit.recent_dates || []).find((d) => d.date === dateIso);
  return match?.status || "";
}

function renderDailyCheckinHabits({ flashHabitIds = [] } = {}) {
  const wrap = $("daily-checkin-habits-wrap");
  const box = $("daily-checkin-habits");
  if (!wrap || !box) return;

  const habits = unremindedHabits();
  if (!habits.length) {
    wrap.hidden = true;
    box.replaceChildren();
    return;
  }

  wrap.hidden = false;
  box.replaceChildren();
  const targetDate = state.dailyCheckin.date || state.selectedDate || localDateIso();
  const pendingCheckins = buildPendingCheckinMap();
  const flashSet = new Set(flashHabitIds);
  const toFlash = [];

  for (const habit of habits) {
    const isDone = habitStatusForDate(habit, targetDate, pendingCheckins) === "done";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chip-btn checkin-habit-chip";
    btn.setAttribute("aria-pressed", String(isDone));
    if (habit.rule_text) btn.title = habit.rule_text;
    setBtnLabel(btn, habit.title, { icon: isDone ? "check" : "" });
    btn.addEventListener("click", async () => {
      const nextStatus = btn.getAttribute("aria-pressed") === "true" ? "clear" : "done";
      const nowDone = nextStatus === "done";
      btn.setAttribute("aria-pressed", String(nowDone));
      setBtnLabel(btn, habit.title, { icon: nowDone ? "check" : "" });
      await actions.toggleExperimentCheckin(habit.id, nextStatus, targetDate);
    });
    box.append(btn);
    if (flashSet.has(habit.id)) toFlash.push(btn);
  }

  if (toFlash.length) flashAutofilled(toFlash);
}

export function openDailyCheckinDialog() {
  const dlg = $("daily-checkin-dialog");
  const ta = $("daily-checkin-text");
  if (!dlg || !ta) return;

  const targetDate = state.selectedDate || localDateIso();
  const todayLog = state.dashboard?.today_log;
  const matchesSelected = todayLog && String(todayLog.local_date || "").slice(0, 10) === targetDate;
  const existingNote = matchesSelected ? String(todayLog.note || "") : "";
  const existingTags = matchesSelected && Array.isArray(todayLog.context_tags) ? [...todayLog.context_tags] : [];

  state.dailyCheckin = {
    date: targetDate,
    note: existingNote,
    tags: existingTags,
    pickerOpen: false,
    busy: false,
  };

  const dateEl = $("daily-checkin-date");
  if (dateEl) dateEl.textContent = prettyShortDate(targetDate);
  ta.value = existingNote;
  setDailyCheckinStatus("");
  renderDailyCheckinHabits();
  renderDailyCheckinTags();
  openDialog(dlg, { initialFocus: ta });
}

async function submitDailyCheckin(e) {
  e.preventDefault();
  if (state.dailyCheckin.busy) return;
  const ta = $("daily-checkin-text");
  const submitBtn = $("daily-checkin-submit-btn");
  const text = String(ta?.value || "").trim();
  if (!text) {
    setDailyCheckinStatus("Write a quick sentence about today first.", "warm");
    return;
  }

  const targetDate = state.dailyCheckin.date || state.selectedDate || localDateIso();
  state.dailyCheckin.busy = true;
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.dataset.loading = "true";
  }
  setDailyCheckinStatus("Matching tags…");

  try {
    const res = await apiJson("/api/daily-checkin", {
      method: "POST",
      body: JSON.stringify({ text, local_date: targetDate }),
    });
    if (Array.isArray(res.user_tags)) {
      state.userTags = res.user_tags;
    }
    const savedTags = Array.isArray(res.daily_log?.context_tags) ? [...res.daily_log.context_tags] : [];
    state.dailyCheckin.note = text;
    state.dailyCheckin.tags = savedTags;
    renderDailyCheckinTags({ flashNewSlugs: savedTags });

    const createdCount = Array.isArray(res.created_tags) ? res.created_tags.length : 0;
    const completedHabits = Array.isArray(res.completed_habits) ? res.completed_habits : [];
    const completedIds = completedHabits.map((h) => h.id).filter(Boolean);
    const statusMsg =
      res.summary ||
      (createdCount
        ? `Matched ${savedTags.length} ${savedTags.length === 1 ? "tag" : "tags"} (${createdCount} new).`
        : savedTags.length
          ? `Matched ${savedTags.length} ${savedTags.length === 1 ? "tag" : "tags"}.`
          : "Saved check-in.");
    setDailyCheckinStatus(
      res.used_ai ? statusMsg : `${statusMsg} (local match)`,
      res.used_ai ? "ok" : "warm",
    );
    await actions.loadDashboard();
    if (completedIds.length) {
      renderDailyCheckinHabits({ flashHabitIds: completedIds });
    }
    showToast(statusMsg, { tone: "ok" });
  } catch (err) {
    setDailyCheckinStatus(err.message || "Could not save check-in.", "warm");
    showToast(err.message || "Could not save check-in", { tone: "danger" });
  } finally {
    state.dailyCheckin.busy = false;
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.dataset.loading = "false";
    }
  }
}

export function wireLogCaptureEvents() {
  $("took-all-meds-btn")?.addEventListener("click", handleTookAllMeds);

  for (const row of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#pulse-form [data-pfield]"))) {
    const field = row.dataset.pfield;
    for (const btn of row.querySelectorAll("button")) {
      btn.addEventListener("click", () => {
        const v = Number(btn.dataset.value);
        state.pulseDraft[field] = state.pulseDraft[field] === v ? null : v;
        syncPulseFormUi();
      });
    }
  }

  $("pulse-note-toggle-btn").addEventListener("click", () => {
    const next = !state.pulseDraft.noteOpen;
    setPulseNoteOpen(next);
    if (next) $("pulse-note")?.focus();
  });
  $("pulse-time-toggle-btn").addEventListener("click", () => {
    setPulseCustomTimeOpen(!state.pulseDraft.customTimeOpen);
    syncPulseFormUi();
    actions.renderDayArc();
  });
  $("pulse-custom-date").addEventListener("input", syncPulseFormUi);
  $("pulse-custom-time").addEventListener("input", syncPulseFormUi);
  $("pulse-note").addEventListener("input", syncPulseFormUi);
  $("pulse-clear-btn").addEventListener("click", resetPulseForm);
  $("pulse-form").addEventListener("submit", submitPulse);
  $("jump-meds-btn")?.addEventListener("click", () => actions.switchTab("setup", "setup-meds-card"));

  // Daily Check-In modal wiring
  $("open-daily-checkin-btn")?.addEventListener("click", openDailyCheckinDialog);
  $("daily-checkin-form")?.addEventListener("submit", submitDailyCheckin);
  $("daily-checkin-habits-link")?.addEventListener("click", () => {
    closeDialog($("daily-checkin-dialog"), "");
    actions.switchTab("habits");
  });
  $("daily-checkin-picker-toggle")?.addEventListener("click", () => {
    state.dailyCheckin.pickerOpen = !state.dailyCheckin.pickerOpen;
    renderDailyCheckinTags();
  });
  $("daily-checkin-text")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      $("daily-checkin-form")?.requestSubmit();
    }
  });
  $("daily-checkin-advisor-btn")?.addEventListener("click", () => {
    const draftNote = String($("daily-checkin-text")?.value || "").trim();
    closeDialog($("daily-checkin-dialog"), "");
    const prompt = draftNote
      ? `Here's my quick check-in for today: "${draftNote}". Help me notice any patterns or clean up tags if helpful.`
      : "Let's do a quick daily check-in about how today went and what stood out for my focus and energy.";
    actions.openAdvisorWithPrompt(prompt);
  });
}
