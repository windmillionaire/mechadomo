import { $ } from "../dom.js";
import {
  MED_TYPE_TEXT,
  formatClock,
  formatElapsedDuration,
  isStimulantMed,
  localDateIso,
  localTimeHHMM,
  medButtonsFor,
  medDisplayName,
  pulseMedEventsList,
  pulseTimestampMs,
  titleCaseLabel,
} from "../format.js";
import { actions, activeMedications, refs, state } from "../state.js";

export function avgHoursToDropForMed(med, isSingle = false) {
  const mc = state.dashboard?.analytics?.med_comparison;
  if (!mc) return null;
  const byMed = Array.isArray(mc.by_medication) ? mc.by_medication : [];
  if (med) {
    const dispLower = medDisplayName(med).toLowerCase();
    const hit = byMed.find(
      (bm) =>
        (bm.med_id && bm.med_id === med.id) ||
        (bm.med_name && bm.med_name.toLowerCase() === dispLower),
    );
    if (hit && hit.avg_hours_to_drop != null) return Number(hit.avg_hours_to_drop);
  }
  if ((isSingle || isStimulantMed(med)) && mc.avg_hours_to_drop != null) {
    return Number(mc.avg_hours_to_drop);
  }
  return null;
}

export function loggedMedStatusForDate(targetDate) {
  const statusByKey = new Map();
  const pulses = [];
  if (targetDate === state.selectedDate) {
    for (const p of state.dashboard?.today_pulses || []) {
      if (!state.pendingDeletes.pulses.has(p.id)) pulses.push(p);
    }
  }
  for (const act of state.pendingOfflineActions || []) {
    if (act.kind === "pulse" && act.payload?.local_date === targetDate) {
      pulses.push(act.payload);
    }
  }
  const record = (key, ev, occurredAtMs, timeLabel) => {
    if (!key) return;
    const prev = statusByKey.get(key);
    if (ev === "took_med") {
      if (!prev || prev.event !== "took_med") {
        statusByKey.set(key, { event: ev, occurredAtMs, timeLabel });
      } else if (
        occurredAtMs != null &&
        (prev.occurredAtMs == null || occurredAtMs >= prev.occurredAtMs)
      ) {
        statusByKey.set(key, { event: ev, occurredAtMs, timeLabel });
      }
    } else if (!prev) {
      statusByKey.set(key, { event: ev, occurredAtMs, timeLabel });
    }
  };
  for (const p of pulses) {
    const ms = pulseTimestampMs(p);
    const tl = String(p.time_label || "");
    for (const ev of pulseMedEventsList(p)) {
      if (ev.event !== "took_med" && ev.event !== "no_med") continue;
      if (ev.med_id) record(`id:${ev.med_id}`, ev.event, ms, tl);
      if (ev.med_name) record(`name:${ev.med_name.toLowerCase()}`, ev.event, ms, tl);
    }
  }
  return statusByKey;
}

export function lookupLoggedMedStatus(statusMap, med) {
  if (!statusMap || !med) return null;
  return (
    statusMap.get(`id:${med.id}`) ||
    statusMap.get(`name:${medDisplayName(med).toLowerCase()}`) ||
    null
  );
}

export function buildMedLoggedBadge(loggedInfo, med, { isToday = true, isSingle = false } = {}) {
  if (!loggedInfo || !loggedInfo.event) return null;
  const badge = document.createElement("span");

  if (loggedInfo.event === "took_med") {
    const clockText =
      formatClock(loggedInfo.timeLabel) ||
      (loggedInfo.occurredAtMs != null ? formatClock(localTimeHHMM(new Date(loggedInfo.occurredAtMs))) : "");
    if (isToday && loggedInfo.occurredAtMs != null) {
      const elapsedMs = Date.now() - loggedInfo.occurredAtMs;
      if (elapsedMs >= 0 && elapsedMs <= 24 * 3600_000) {
        const elapsedText = formatElapsedDuration(elapsedMs);
        const elapsedHrs = elapsedMs / 3600_000;
        const avgDrop = avgHoursToDropForMed(med, isSingle);
        const nearDrop =
          avgDrop != null &&
          avgDrop >= 1 &&
          (isStimulantMed(med) || isSingle) &&
          elapsedHrs >= Math.max(0.5, avgDrop - 1.0) &&
          elapsedHrs <= avgDrop + 3.0;
        badge.className = nearDrop
          ? "badge badge-warn med-logged-pill num"
          : "badge badge-ok med-logged-pill num";
        badge.textContent = clockText ? `Took ${clockText} · ${elapsedText}` : `Took · ${elapsedText}`;
        badge.title = nearDrop
          ? `Approaching your typical ~${avgDrop}h wear-off window`
          : "Marked Took earlier today";
        return badge;
      }
    }
    badge.className = "badge badge-ok med-logged-pill num";
    badge.textContent = clockText ? `Took ${clockText} ✓` : isToday ? "Logged Today ✓" : "Logged ✓";
    badge.title = "Marked Took earlier";
    return badge;
  }

  badge.className = "badge badge-med-skip med-logged-pill";
  badge.textContent = isToday ? "Skipped Today" : "Skipped";
  badge.title = "Marked Skipped earlier";
  return badge;
}

export function renderMedControls({
  fallbackEl,
  rowsEl,
  legendLabelEl,
  hintEl,
  medsList,
  draft,
  onChange,
  loggedStatusMap = null,
  isToday = true,
  idPrefix = "pulse",
}) {
  if (!fallbackEl || !rowsEl) return;

  if (!medsList.length) {
    if (legendLabelEl) legendLabelEl.textContent = "Medication";
    if (hintEl) hintEl.textContent = "";
    fallbackEl.hidden = false;
    rowsEl.hidden = true;
    if (rowsEl.dataset.renderSig) {
      rowsEl.replaceChildren();
      rowsEl.dataset.renderSig = "";
    }
    for (const btn of fallbackEl.querySelectorAll("button")) {
      btn.setAttribute("aria-pressed", String(btn.dataset.value === (draft.med_event || "")));
    }
    return;
  }

  fallbackEl.hidden = true;
  rowsEl.hidden = false;

  if (medsList.length === 1) {
    const med = medsList[0];
    const loggedInfo = lookupLoggedMedStatus(loggedStatusMap, med);
    if (legendLabelEl) legendLabelEl.textContent = "Medication";
    if (hintEl) {
      hintEl.replaceChildren(document.createTextNode(`· ${medDisplayName(med)}`));
      const badge = buildMedLoggedBadge(loggedInfo, med, { isToday, isSingle: true });
      if (badge) {
        hintEl.append(document.createTextNode(" "), badge);
      }
    }

    const sig = `single:${med.id}:${medDisplayName(med)}:${med.med_type}`;
    if (rowsEl.dataset.renderSig !== sig) {
      rowsEl.replaceChildren();
      const buttons = medButtonsFor(med);
      const seg = document.createElement("div");
      seg.className = `seg-row ${buttons.length === 4 ? "seg-row-4" : "seg-row-2"}`;
      seg.dataset.medId = med.id;
      seg.setAttribute("role", "group");
      seg.setAttribute("aria-label", `${medDisplayName(med)} status`);

      for (const [evVal, label] of buttons) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "seg-btn";
        b.dataset.medId = med.id;
        b.dataset.value = evVal;
        b.setAttribute("aria-label", `${label} ${medDisplayName(med)}`);
        b.textContent = label;
        b.addEventListener("click", () => {
          if (draft.med_events[med.id] === evVal) delete draft.med_events[med.id];
          else draft.med_events[med.id] = evVal;
          onChange();
        });
        seg.append(b);
      }
      rowsEl.append(seg);
      rowsEl.dataset.renderSig = sig;
    }

    for (const btn of rowsEl.querySelectorAll("button[data-med-id]")) {
      const pressed = draft.med_events[btn.dataset.medId] === btn.dataset.value;
      btn.setAttribute("aria-pressed", String(pressed));
    }
    return;
  }

  // 2+ medications: one compact row per medication
  if (legendLabelEl) legendLabelEl.textContent = "Medications";
  if (hintEl) {
    const allActive = medsList.every((m) => !m._paused && !m._historical);
    hintEl.textContent = allActive ? `· ${medsList.length} active` : `· ${medsList.length} meds`;
  }

  const sig =
    "multi:" +
    medsList
      .map((m) => `${m.id}:${medDisplayName(m)}:${m.med_type}:${m._paused ? 1 : 0}:${m._historical ? 1 : 0}`)
      .join("|");

  if (rowsEl.dataset.renderSig !== sig) {
    rowsEl.replaceChildren();
    medsList.forEach((med, idx) => {
      const row = document.createElement("div");
      row.className = "med-log-row";
      row.dataset.medId = med.id;

      const head = document.createElement("div");
      head.className = "med-log-row-head";

      const titleWrap = document.createElement("div");
      titleWrap.className = "med-log-title-wrap";
      const nameId = `${idPrefix}-med-name-${idx}`;
      const nameEl = document.createElement("span");
      nameEl.id = nameId;
      nameEl.className = "med-log-name";
      nameEl.textContent = medDisplayName(med);
      titleWrap.append(nameEl);

      if (med.med_type) {
        const typePill = document.createElement("span");
        typePill.className = "badge med-type-pill";
        typePill.textContent = MED_TYPE_TEXT[med.med_type] || titleCaseLabel(med.med_type);
        titleWrap.append(typePill);
      }
      if (med._paused) {
        const pPill = document.createElement("span");
        pPill.className = "badge";
        pPill.textContent = "Paused";
        titleWrap.append(pPill);
      } else if (med._historical) {
        const hPill = document.createElement("span");
        hPill.className = "badge";
        hPill.textContent = "Past";
        titleWrap.append(hPill);
      }
      head.append(titleWrap);

      const loggedSlot = document.createElement("span");
      loggedSlot.className = "med-logged-slot";
      loggedSlot.dataset.medSlot = med.id;
      head.append(loggedSlot);

      const buttons = medButtonsFor(med);
      const seg = document.createElement("div");
      seg.className = `seg-row ${buttons.length === 4 ? "seg-row-4" : "seg-row-2"} med-seg-row`;
      seg.setAttribute("role", "group");
      seg.setAttribute("aria-labelledby", nameId);

      for (const [evVal, label] of buttons) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "seg-btn med-seg-btn";
        b.dataset.medId = med.id;
        b.dataset.value = evVal;
        b.setAttribute("aria-label", `${label} ${medDisplayName(med)}`);
        b.textContent = label;
        b.addEventListener("click", () => {
          if (draft.med_events[med.id] === evVal) delete draft.med_events[med.id];
          else draft.med_events[med.id] = evVal;
          onChange();
        });
        seg.append(b);
      }

      row.append(head, seg);
      rowsEl.append(row);
    });
    rowsEl.dataset.renderSig = sig;
  }

  const medsById = new Map(medsList.map((m) => [m.id, m]));
  for (const slot of rowsEl.querySelectorAll("[data-med-slot]")) {
    const med = medsById.get(slot.dataset.medSlot);
    const loggedInfo = lookupLoggedMedStatus(loggedStatusMap, med);
    const badge = buildMedLoggedBadge(loggedInfo, med, { isToday, isSingle: false });
    slot.replaceChildren();
    if (badge) slot.append(badge);
  }

  for (const btn of rowsEl.querySelectorAll("button[data-med-id]")) {
    const pressed = draft.med_events[btn.dataset.medId] === btn.dataset.value;
    btn.setAttribute("aria-pressed", String(pressed));
  }
}

export function pulseSubmitTargetDate() {
  return state.pulseDraft.customTimeOpen && $("pulse-custom-date")?.value
    ? $("pulse-custom-date").value
    : localDateIso();
}

export function renderPulseMedControls() {
  const targetDate =
    state.pulseDraft.customTimeOpen && $("pulse-custom-date")?.value
      ? $("pulse-custom-date").value
      : state.selectedDate || localDateIso();
  const loggedMap = loggedMedStatusForDate(targetDate);
  const actives = activeMedications();
  renderMedControls({
    fallbackEl: $("pulse-med-fallback"),
    rowsEl: $("pulse-med-rows"),
    legendLabelEl: $("pulse-med-legend-label"),
    hintEl: $("active-med-hint"),
    medsList: actives,
    draft: state.pulseDraft,
    onChange: () => actions.syncPulseFormUi(),
    loggedStatusMap: loggedMap,
    isToday: targetDate === localDateIso(),
    idPrefix: "pulse",
  });

  const tookAllBtn = $("took-all-meds-btn");
  if (tookAllBtn) {
    const submitDate = pulseSubmitTargetDate();
    const sameLoadedDay = submitDate === state.selectedDate;
    const submitLoggedMap = sameLoadedDay ? loggedMedStatusForDate(submitDate) : null;
    const unlogged = submitLoggedMap
      ? actives.filter((m) => lookupLoggedMedStatus(submitLoggedMap, m)?.event !== "took_med")
      : [];
    const showTookAll = sameLoadedDay && actives.length >= 2 && unlogged.length >= 2;
    tookAllBtn.hidden = !showTookAll;
    if (showTookAll) {
      tookAllBtn.textContent =
        unlogged.length === actives.length ? "Took All" : `Took All (${unlogged.length})`;
    }
  }
}

export function stopDoseRefreshTimer() {
  if (refs.doseTimerInterval !== null) {
    window.clearInterval(refs.doseTimerInterval);
    refs.doseTimerInterval = null;
  }
}

export function startDoseRefreshTimer() {
  stopDoseRefreshTimer();
  refs.doseTimerInterval = window.setInterval(() => {
    if (
      (state.user || state.offlineMode) &&
      !$("app-shell")?.hidden &&
      state.activeTab === "log" &&
      state.selectedDate === localDateIso()
    ) {
      renderPulseMedControls();
      actions.renderDayArc();
    }
  }, 60_000);
}
