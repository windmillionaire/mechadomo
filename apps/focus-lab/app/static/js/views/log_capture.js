import { closeDialog, flashAutofilled, makeUiIcon, openDialog, scrollIntoViewSafe } from "toolbox-ui";
import { apiJson } from "../api.js";
import { $, setBtnLabel, showToast } from "../dom.js";
import {
  buildMedPayloadFromDraft,
  buildOccurredAtIso,
  detectClientTimezone,
  formatClock,
  formatMedEventPill,
  humanDateLabel,
  localDateIso,
  localTimeHHMM,
  medDisplayName,
  pulseMedEventsList,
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
  facetOptionText,
  facetSpec,
  shouldShowMedsOnLog,
  state,
  tagLabelFor,
} from "../state.js";
import {
  loggedMedStatusForDate,
  lookupLoggedMedStatus,
  pulseSubmitTargetDate,
  renderPulseMedControls,
} from "./med_controls.js";

export function renderPulseTagsRow() {
  const tagBox = $("pulse-tags-row");
  if (!tagBox) return;
  tagBox.replaceChildren();
  const showMedFeels = shouldShowMedsOnLog();
  const visibleTags = (state.userTags || []).filter((t) => {
    if (state.pendingDeletes.tags.has(t.slug)) return false;
    if (!showMedFeels && t.category === "feel" && !state.pulseDraft.tags.includes(t.slug)) {
      return false;
    }
    return true;
  });
  visibleTags.sort((a, b) => {
    const aFeel = a.category === "feel" ? 1 : 0;
    const bFeel = b.category === "feel" ? 1 : 0;
    return aFeel - bFeel;
  });
  const activeSlugs = new Set((state.userTags || []).filter((t) => !state.pendingDeletes.tags.has(t.slug)).map((t) => t.slug));
  state.pulseDraft.tags = state.pulseDraft.tags.filter((s) => activeSlugs.has(s));

  for (const tag of visibleTags) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chip-btn";
    b.dataset.value = tag.slug;
    b.setAttribute("aria-pressed", String(state.pulseDraft.tags.includes(tag.slug)));
    b.textContent = tag.label;
    b.addEventListener("click", () => {
      const idx = state.pulseDraft.tags.indexOf(tag.slug);
      if (idx >= 0) state.pulseDraft.tags.splice(idx, 1);
      else state.pulseDraft.tags.push(tag.slug);
      syncPulseFormUi();
    });
    tagBox.append(b);
  }

  const addChip = document.createElement("button");
  addChip.type = "button";
  addChip.className = "chip-btn chip-btn-add";
  addChip.textContent = "+ Tag";
  addChip.title = "Add a new quick tag";
  addChip.addEventListener("click", () => {
    const dlg = $("quick-tag-dialog");
    const inp = $("quick-tag-label");
    if (!dlg || !inp) return;
    inp.value = "";
    openDialog(dlg, { initialFocus: inp });
  });
  tagBox.append(addChip);

  const jumpBtn = $("jump-tags-btn");
  if (jumpBtn) {
    jumpBtn.textContent = state.tagSuggestions.length
      ? `Edit (${state.tagSuggestions.length} suggested)`
      : "Edit";
  }
}

export function renderLogTab() {
  const today = localDateIso();
  const isToday = state.selectedDate === today;
  const headingText = humanDateLabel(state.selectedDate);
  $("timeline-heading").textContent = headingText;
  const sumTitle = $("timeline-summary-title");
  if (sumTitle) sumTitle.textContent = headingText;
  $("next-day-btn").disabled = state.selectedDate >= today;
  $("today-jump-btn").hidden = isToday;
  const dateJump = $("timeline-date-jump");
  if (dateJump) {
    dateJump.max = today;
    if (document.activeElement !== dateJump) {
      dateJump.value = state.selectedDate;
    }
  }
  const cov = state.dashboard?.analytics?.coverage;
  if (cov) {
    $("coverage-sub").textContent = `${cov.logged_7} of last 7 days · ${cov.pulses_7} ${cov.pulses_7 === 1 ? "entry" : "entries"}`;
  } else {
    $("coverage-sub").textContent = "";
  }
  renderActiveExperiments();
  actions.renderDayArc();
  actions.renderTodayMoments();
  renderPulseMedControls();
}

export function renderActiveExperiments() {
  const box = $("active-exp-container");
  if (!box) return;
  box.replaceChildren();
  const exps = (state.dashboard?.analytics?.experiments || []).filter((e) => e.status === "active");
  if (!exps.length) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  const pendingCheckinByKey = buildPendingCheckinMap();
  const todayIso = localDateIso();

  for (const exp of exps) {
    const queuedToday = pendingCheckinByKey.get(`${exp.id}:${todayIso}`);
    const effectiveStatus =
      queuedToday !== undefined
        ? queuedToday === "clear"
          ? ""
          : queuedToday
        : exp.today_status;

    const strip = document.createElement("div");
    strip.className = "exp-compact-strip";

    const info = document.createElement("div");
    info.className = "exp-compact-info";
    const title = document.createElement("span");
    title.className = "exp-compact-title";
    title.textContent = exp.title;
    const dayBadge = document.createElement("span");
    dayBadge.className = "badge badge-accent num";
    dayBadge.textContent = `Day ${exp.elapsed_days}/${exp.target_days}`;
    info.append(title, dayBadge);
    if (exp.ready_for_verdict) {
      const revBadge = document.createElement("span");
      revBadge.className = "badge badge-warn";
      revBadge.textContent = "Ready to review";
      info.append(revBadge);
    }

    const rowActions = document.createElement("div");
    rowActions.className = "exp-compact-actions";

    const doneBtn = document.createElement("button");
    doneBtn.type = "button";
    doneBtn.className =
      effectiveStatus === "done" ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";
    doneBtn.setAttribute("aria-pressed", String(effectiveStatus === "done"));
    setBtnLabel(doneBtn, "Did it", { icon: effectiveStatus === "done" ? "check" : "" });
    doneBtn.addEventListener("click", () =>
      toggleExperimentCheckin(exp.id, effectiveStatus === "done" ? "clear" : "done", todayIso),
    );

    const skipBtn = document.createElement("button");
    skipBtn.type = "button";
    skipBtn.className =
      effectiveStatus === "skipped" ? "btn btn-secondary btn-sm" : "btn btn-ghost btn-sm";
    skipBtn.setAttribute("aria-pressed", String(effectiveStatus === "skipped"));
    setBtnLabel(skipBtn, effectiveStatus === "skipped" ? "Skipped" : "Skip");
    skipBtn.addEventListener("click", () =>
      toggleExperimentCheckin(exp.id, effectiveStatus === "skipped" ? "clear" : "skipped", todayIso),
    );

    rowActions.append(doneBtn, skipBtn);
    if (exp.ready_for_verdict) {
      const revBtn = document.createElement("button");
      revBtn.type = "button";
      revBtn.className = "btn btn-primary btn-sm";
      setBtnLabel(revBtn, "Review");
      revBtn.addEventListener("click", () => actions.openVerdictDialog(exp));
      rowActions.append(revBtn);
    }

    strip.append(info, rowActions);
    box.append(strip);
  }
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
    renderActiveExperiments();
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
      setBtnLabel(btn, "Add a note", { icon: "plus" });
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
  const actives = activeMedications();
  const hasMedInput = actives.length
    ? Object.values(state.pulseDraft.med_events || {}).some(Boolean)
    : Boolean(state.pulseDraft.med_event);
  return (
    state.pulseDraft.focus != null ||
    state.pulseDraft.mood != null ||
    state.pulseDraft.energy != null ||
    hasMedInput ||
    state.pulseDraft.tags.length > 0 ||
    Boolean($("pulse-note")?.value.trim())
  );
}

function hasPulseInput() {
  return hasPulseContentInput() || state.pulseDraft.customTimeOpen;
}

export function syncPulseFormUi() {
  for (const row of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#pulse-form [data-pfield]"))) {
    const field = row.dataset.pfield;
    if (field === "med_event") continue;
    const cur = state.pulseDraft[field];
    for (const btn of row.querySelectorAll("button")) {
      btn.setAttribute("aria-pressed", String(Number(btn.dataset.value) === cur));
    }
  }
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#pulse-tags-row .chip-btn[data-value]"))) {
    btn.setAttribute("aria-pressed", String(state.pulseDraft.tags.includes(btn.dataset.value)));
  }
  renderPulseMedControls();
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
      setBtnLabel(noteBtn, "Add a note", { icon: "plus" });
    }
  }
  const saveStampBtn = $("pulse-save-stamp-btn");
  if (saveStampBtn) saveStampBtn.hidden = !hasPulseContentInput();
  $("pulse-clear-btn").hidden = !hasPulseInput();
}

function summarizePulsePreset(p) {
  const parts = [];
  if (p.focus) parts.push(`${facetSpec("focus").label} ${facetOptionText("focus", p.focus)}`);
  if (p.mood) parts.push(`${facetSpec("mood").label} ${facetOptionText("mood", p.mood)}`);
  if (p.energy) parts.push(`${facetSpec("energy").label} ${facetOptionText("energy", p.energy)}`);
  for (const mev of pulseMedEventsList(p)) {
    parts.push(formatMedEventPill(mev));
  }
  if (p.activity) parts.push(p.activity);
  for (const slug of p.tags || []) {
    parts.push(tagLabelFor(slug));
  }
  if (p.note) parts.push(`"${p.note.slice(0, 28)}"`);
  return parts.join(" · ") || "Capture stamp";
}

function buildStampPayloadFromForm() {
  const note = ($("pulse-note")?.value || "").trim();
  const medPayload = buildMedPayloadFromDraft(state.pulseDraft, activeMedications());
  return {
    focus: state.pulseDraft.focus,
    mood: state.pulseDraft.mood,
    energy: state.pulseDraft.energy,
    med_event: medPayload.med_event,
    med_id: medPayload.med_id,
    med_name: medPayload.med_name,
    med_events: medPayload.med_events,
    tags: [...state.pulseDraft.tags],
    note,
  };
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
    $("capture-status").textContent = `Logged at ${formatClock(payload.time_label)}`;
    setTimeout(() => {
      if ($("capture-status").textContent.startsWith("Logged")) $("capture-status").textContent = "";
    }, 2500);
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
              showToast("Undid quick log");
            } catch (err) {
              showToast(err.message || "Failed to undo quick log", { tone: "danger" });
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
    $("capture-status").textContent = "Queued offline";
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

async function handleTookAllMeds() {
  const useCustomTime = state.pulseDraft.customTimeOpen;
  const chosenDate = pulseSubmitTargetDate();
  if (chosenDate !== state.selectedDate) return;
  const loggedMap = loggedMedStatusForDate(chosenDate);
  const actives = activeMedications();
  const unlogged = actives.filter((m) => lookupLoggedMedStatus(loggedMap, m)?.event !== "took_med");
  if (unlogged.length < 2) return;

  if (hasPulseContentInput()) {
    const flashed = [];
    for (const m of unlogged) {
      state.pulseDraft.med_events[m.id] = "took_med";
    }
    syncPulseFormUi();
    for (const m of unlogged) {
      const row = document.querySelector(`#pulse-med-rows [data-med-id="${CSS.escape(m.id)}"]`);
      if (row) flashed.push(row);
    }
    flashAutofilled(flashed);
    showToast(`Marked ${unlogged.length} meds as Took — tap Log entry to save`, { tone: "ok", durationMs: 3200 });
    return;
  }

  const chosenTime = useCustomTime && $("pulse-custom-time").value ? $("pulse-custom-time").value : localTimeHHMM();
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
  if (useCustomTime) {
    payload.occurred_at = buildOccurredAtIso(chosenDate, chosenTime);
  }
  const namesText = unlogged.map(medDisplayName).join(" + ");
  await quickSubmitPulseWithUndo(payload, `Logged ${namesText}`);
}

export function renderQuickPresetsBar() {
  const bar = $("quick-presets-bar");
  const row = $("quick-presets-row");
  if (!bar || !row) return;
  row.replaceChildren();
  const stamps = (state.captureStamps || []).filter((s) => !state.pendingDeletes.stamps.has(s.id));
  bar.hidden = stamps.length === 0;
  for (const stamp of stamps) {
    const pill = document.createElement("span");
    pill.className = "preset-pill";

    const summary = summarizePulsePreset(stamp);
    const runBtn = document.createElement("button");
    runBtn.type = "button";
    runBtn.className = "preset-run-btn";
    runBtn.textContent = stamp.name;
    runBtn.title = `Apply: ${summary}`;
    runBtn.setAttribute("aria-label", `Apply stamp ${stamp.name}: ${summary}`);
    runBtn.addEventListener("click", () => applyCaptureStamp(stamp));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-chip-close btn-icon-danger preset-del-btn";
    delBtn.ariaLabel = `Delete stamp ${stamp.name}`;
    delBtn.title = "Delete stamp";
    delBtn.append(makeUiIcon("close", "ui-icon-sm"));
    delBtn.addEventListener("click", () => {
      state.pendingDeletes.stamps.add(stamp.id);
      renderQuickPresetsBar();
      showToast(`Deleted stamp "${stamp.name}"`, {
        tone: "warm",
        onUndo: () => {
          state.pendingDeletes.stamps.delete(stamp.id);
          renderQuickPresetsBar();
        },
        onCommit: async () => {
          try {
            const resp = await fetch(`/api/stamps/${encodeURIComponent(stamp.id)}`, {
              method: "DELETE",
              credentials: "same-origin",
              keepalive: true,
            });
            if (!resp.ok && resp.status !== 404) {
              throw new Error("Failed to delete stamp");
            }
            state.pendingDeletes.stamps.delete(stamp.id);
            state.captureStamps = (state.captureStamps || []).filter((s) => s.id !== stamp.id);
            renderQuickPresetsBar();
          } catch (err) {
            state.pendingDeletes.stamps.delete(stamp.id);
            renderQuickPresetsBar();
            showToast(err.message || "Failed to delete stamp", { tone: "danger" });
          }
        },
      });
    });

    pill.append(runBtn, delBtn);
    row.append(pill);
  }
}

function applyCaptureStamp(stamp) {
  const actives = activeMedications();
  const stampMedEvents = pulseMedEventsList(stamp);
  const nextMedEvents = {};
  let fallbackMedEvent = "";

  if (actives.length) {
    for (const ev of stampMedEvents) {
      let target =
        (ev.med_id && actives.find((m) => m.id === ev.med_id)) ||
        (ev.med_name && actives.find((m) => medDisplayName(m).toLowerCase() === ev.med_name.toLowerCase()));
      if (!target && ev.med_name) {
        const lowerName = ev.med_name.toLowerCase();
        const byBase = actives.filter((m) => lowerName.startsWith(String(m.name || "").trim().toLowerCase()));
        if (byBase.length === 1) target = byBase[0];
      }
      if (!target && !ev.med_id && !ev.med_name && actives.length === 1) {
        target = actives[0];
      }
      if (target) {
        nextMedEvents[target.id] = ev.event;
      }
    }
  } else {
    fallbackMedEvent = stampMedEvents[0]?.event || stamp.med_event || "";
  }

  const activeTagSlugs = new Set(
    (state.userTags || [])
      .filter((t) => !state.pendingDeletes.tags.has(t.slug))
      .map((t) => t.slug),
  );
  const appliedTags = (Array.isArray(stamp.tags) ? stamp.tags : []).filter((s) => activeTagSlugs.has(s));

  state.pulseDraft.focus = stamp.focus ?? null;
  state.pulseDraft.mood = stamp.mood ?? null;
  state.pulseDraft.energy = stamp.energy ?? null;
  state.pulseDraft.med_event = fallbackMedEvent;
  state.pulseDraft.med_events = nextMedEvents;
  state.pulseDraft.tags = appliedTags;

  const noteEl = $("pulse-note");
  const stampNote = String(stamp.note || "").trim();
  if (noteEl) noteEl.value = stampNote;
  setPulseNoteOpen(Boolean(stampNote));
  syncPulseFormUi();

  const touched = [];
  if (state.pulseDraft.focus != null && $("facet-group-focus")) touched.push($("facet-group-focus"));
  if (state.pulseDraft.mood != null && $("facet-group-mood")) touched.push($("facet-group-mood"));
  if (state.pulseDraft.energy != null && $("facet-group-energy")) touched.push($("facet-group-energy"));
  if ((fallbackMedEvent || Object.keys(nextMedEvents).length > 0) && $("pulse-med-fieldset")) {
    touched.push($("pulse-med-fieldset"));
  }
  if (appliedTags.length && $("pulse-tags-fieldset")) touched.push($("pulse-tags-fieldset"));
  if (stampNote && $("pulse-note-wrap")) touched.push($("pulse-note-wrap"));
  if (touched.length) flashAutofilled(touched);

  const statusEl = $("capture-status");
  if (statusEl) {
    statusEl.textContent = `Applied "${stamp.name}"`;
    setTimeout(() => {
      if (statusEl.textContent === `Applied "${stamp.name}"`) statusEl.textContent = "";
    }, 2400);
  }
}

function openSaveStampDialog() {
  if (!hasPulseContentInput()) {
    showToast("Select at least one rating, med, tag, or note first.", { tone: "warm" });
    return;
  }
  const dlg = $("save-stamp-dialog");
  const inp = $("save-stamp-name");
  const preview = $("save-stamp-preview");
  if (!dlg || !inp) return;
  if (preview) {
    preview.textContent = summarizePulsePreset(buildStampPayloadFromForm());
  }
  inp.value = "";
  openDialog(dlg, { initialFocus: inp });
}

async function submitSaveStamp(e) {
  e.preventDefault();
  const inp = $("save-stamp-name");
  const name = (inp?.value || "").trim();
  if (!name) return;
  const payload = {
    name,
    ...buildStampPayloadFromForm(),
  };
  const submitBtn = $("save-stamp-submit-btn");
  if (submitBtn) submitBtn.disabled = true;
  try {
    const res = await apiJson("/api/stamps", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    if (Array.isArray(res.stamps)) {
      state.captureStamps = res.stamps;
    } else if (res.stamp) {
      state.captureStamps = [
        ...(state.captureStamps || []).filter((s) => s.id !== res.stamp.id),
        res.stamp,
      ];
    }
    closeDialog($("save-stamp-dialog"), "");
    renderQuickPresetsBar();
    showToast(`Saved stamp "${res.stamp?.name || name}"`, { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Could not save stamp", { tone: "danger" });
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}

export function resetPulseForm() {
  state.selectedArcBackfillHour = null;
  state.pulseDraft = {
    focus: null,
    mood: null,
    energy: null,
    med_event: "",
    med_events: {},
    tags: [],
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
  const medPayload = buildMedPayloadFromDraft(state.pulseDraft, activeMedications());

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
    med_event: medPayload.med_event,
    med_id: medPayload.med_id,
    med_name: medPayload.med_name,
    med_events: medPayload.med_events,
    tags: [...state.pulseDraft.tags],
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
    !payload.med_event &&
    !payload.med_events.length &&
    !payload.tags.length &&
    !payload.note
  ) {
    showToast("Tap at least one button, tag, or note.", { tone: "warm" });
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
    $("capture-status").textContent = `Logged at ${formatClock(payload.time_label)}`;
    setBtnLabel(submitBtn, "Saved", { icon: "check" });
    setTimeout(() => {
      setBtnLabel(submitBtn, "Log");
      if ($("capture-status").textContent.startsWith("Logged")) $("capture-status").textContent = "";
    }, 1400);
    await actions.loadDashboard();
    showToast("Logged", {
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

export function wireLogCaptureEvents() {
  renderPulseTagsRow();
  renderQuickPresetsBar();
  $("took-all-meds-btn").addEventListener("click", handleTookAllMeds);

  for (const row of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#pulse-form [data-pfield]"))) {
    const field = row.dataset.pfield;
    for (const btn of row.querySelectorAll("button")) {
      btn.addEventListener("click", () => {
        if (field === "med_event") {
          const v = btn.dataset.value;
          state.pulseDraft.med_event = state.pulseDraft.med_event === v ? "" : v;
        } else {
          const v = Number(btn.dataset.value);
          state.pulseDraft[field] = state.pulseDraft[field] === v ? null : v;
        }
        syncPulseFormUi();
      });
    }
  }
  $("pulse-note-toggle-btn").addEventListener("click", () => {
    const next = !state.pulseDraft.noteOpen;
    setPulseNoteOpen(next);
    if (next) $("pulse-note")?.focus();
  });
  $("pulse-save-stamp-btn")?.addEventListener("click", openSaveStampDialog);
  $("save-stamp-form")?.addEventListener("submit", submitSaveStamp);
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
  $("jump-tags-btn").addEventListener("click", () => actions.switchTab("setup", "setup-tags-card"));
  $("jump-meds-btn").addEventListener("click", () => actions.switchTab("setup", "setup-meds-card"));
}
