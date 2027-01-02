/* Health Tracker — Timeline View, Day Rollups & Symptom Trigger Context */

import { createCardActions, showToast, tbIcon } from "toolbox-ui";
import { openAdvisorWithPrompt } from "../advisor.js";
import { apiJson, loadAllData, scheduleUndoableDelete } from "../api.js";
import { $, formatDayGroupHeading, formatTimelineShortTime, prevIsoDateStr } from "../dom.js";
import {
  createTimelineTypeBadge,
  currentProfile,
  formatBpReading,
  formatDistance,
  formatSleepSummary,
  formatTimelineTags,
  formatTimelineTypeLabel,
  formatTrackerValue,
  formatWeight,
} from "../format.js";
import { openEditEntryDialog, openEditVitalDialog } from "../modals/editors.js";
import { pendingDeletes, state } from "../state.js";
import { quickLogEntryAgain } from "./today.js";
import { openEditMedEventDialog, openEditTrackerLogDialog } from "./trackers.js";

export function buildDayRollupSummary(dayDate, dayItems, seriesByDate, prof) {
  const rec = seriesByDate.get(dayDate);
  const bits = [];
  if (rec) {
    if (rec.sleep_hours != null) bits.push(`${Number(Number(rec.sleep_hours).toFixed(1))}h sleep`);
    if (rec.bp_systolic != null && rec.bp_diastolic != null) {
      bits.push(`${Math.round(rec.bp_systolic)}/${Math.round(rec.bp_diastolic)}`);
    }
    if (rec.weight_lb != null) bits.push(formatWeight(rec.weight_lb, prof));
    if (rec.kcal_est > 0) bits.push(`~${Math.round(rec.kcal_est).toLocaleString()} kcal`);
    if (rec.active_min > 0) bits.push(`${Math.round(rec.active_min)}m active`);
  } else {
    let kcal = 0;
    let act = 0;
    let sleepHrs = null;
    let bpSys = null;
    let bpDia = null;
    for (const it of dayItems || []) {
      if (it.kind === "entry") {
        const m = it.data.metrics || {};
        if (m.kcal) kcal += Number(m.kcal);
        if (it.data.entry_type === "activity" && m.duration_min) act += Number(m.duration_min);
      } else if (it.kind === "vital") {
        if (it.data.vital_type === "sleep" && it.data.sleep_hours != null && sleepHrs === null) {
          sleepHrs = Number(it.data.sleep_hours);
        }
        if (it.data.vital_type === "bp" && it.data.systolic != null && it.data.diastolic != null && bpSys === null) {
          bpSys = Math.round(Number(it.data.systolic));
          bpDia = Math.round(Number(it.data.diastolic));
        }
      }
    }
    if (sleepHrs !== null) bits.push(`${Number(sleepHrs.toFixed(1))}h sleep`);
    if (bpSys !== null && bpDia !== null) bits.push(`${bpSys}/${bpDia}`);
    if (kcal > 0) bits.push(`~${Math.round(kcal).toLocaleString()} kcal`);
    if (act > 0) bits.push(`${Math.round(act)}m active`);
  }
  return bits.join(" · ");
}

export function buildSymptomTriggerFlags(dayDate, seriesByDate) {
  const dayRec = seriesByDate.get(dayDate);
  const prevRec = seriesByDate.get(prevIsoDateStr(dayDate));
  if (!dayRec && !prevRec) return [];
  const flags = [];
  if (dayRec?.sleep_hours != null && Number(dayRec.sleep_hours) < 6.5) {
    flags.push(`Sleep ${Number(Number(dayRec.sleep_hours).toFixed(1))}h`);
  }
  if (dayRec?.late_caffeine_13 || prevRec?.late_caffeine_13) {
    flags.push("Late caf");
  } else if ((dayRec?.caffeine_mg || 0) >= 300) {
    flags.push(`${Math.round(dayRec.caffeine_mg)}mg caf`);
  }
  if (dayRec?.high_sodium_day || prevRec?.high_sodium_day) {
    flags.push("High Na");
  }
  if (dayRec?.had_alcohol || prevRec?.had_alcohol) {
    const d = Math.max(Number(dayRec?.std_drinks || 0), Number(prevRec?.std_drinks || 0));
    flags.push(d > 0 ? `Alcohol ${d} drk` : "Alcohol");
  }
  const subNames = new Set();
  for (const r of [dayRec, prevRec]) {
    for (const s of Object.values(r?.substances || {})) {
      if (s?.name) subNames.add(s.name);
    }
    for (const pn of r?.prn_med_names || []) {
      if (pn) subNames.add(pn);
    }
  }
  if (subNames.size) {
    flags.push([...subNames].slice(0, 2).join(", "));
  }
  if (prevRec?.late_dinner || dayRec?.late_dinner) {
    flags.push("Late dinner");
  }
  if (
    dayRec?.bp_systolic != null &&
    dayRec?.bp_diastolic != null &&
    (dayRec.bp_systolic >= 135 || dayRec.bp_diastolic >= 85)
  ) {
    flags.push(`BP ${Math.round(dayRec.bp_systolic)}/${Math.round(dayRec.bp_diastolic)}`);
  }
  return flags;
}

export function renderTimeline() {
  const list = $("timeline-list");
  list.replaceChildren();
  const filt = state.timelineFilter;
  const searchQ = state.timelineSearch.trim().toLowerCase();
  const prof = currentProfile();

  const clearBtn = $("timeline-clear-filters-btn");
  if (clearBtn) {
    clearBtn.hidden = !(searchQ || state.timelineStart || state.timelineEnd);
  }
  const hasDateFilter = Boolean(state.timelineStart || state.timelineEnd);
  const controlsEl = $("timeline-controls");
  const datesToggle = $("timeline-dates-toggle");
  const datesVisible = Boolean(state.timelineDatesOpen || hasDateFilter);
  if (controlsEl) {
    controlsEl.dataset.datesOpen = String(datesVisible);
  }
  if (datesToggle) {
    datesToggle.setAttribute("aria-expanded", String(datesVisible));
    datesToggle.dataset.active = String(hasDateFilter);
  }

  const trackerFilterBtn = $("timeline-filter-tracker");
  const hasAnyTrackers = Boolean((state.trackers || []).length || (state.trackerLogs || []).length);
  if (trackerFilterBtn) {
    trackerFilterBtn.hidden = !hasAnyTrackers;
  }

  const trackersById = new Map((state.trackers || []).map((t) => [t.id, t]));
  const combined = [];
  for (const e of state.entries) {
    if (pendingDeletes.has(`entry:${e.id}`)) continue;
    combined.push({ kind: "entry", sortKey: e.occurred_at || e.local_date, data: e });
  }
  for (const v of state.vitals) {
    if (pendingDeletes.has(`vital:${v.id}`)) continue;
    if (v.vital_type === "checkin") continue;
    if (searchQ) {
      const weightText = v.weight_lb != null ? formatWeight(v.weight_lb, prof) : "";
      const sleepText = v.vital_type === "sleep" ? formatSleepSummary(v) : "";
      const hay =
        `${v.vital_type} ${formatTimelineTypeLabel(v.vital_type)} ${v.weight_lb ?? ""} ${weightText} ${v.systolic ?? ""}/${v.diastolic ?? ""} ${v.pulse ?? ""} ${v.sleep_hours ?? ""} ${v.bedtime || ""} ${v.wake_time || ""} ${sleepText} ${v.notes || ""} ${v.local_date || ""}`.toLowerCase();
      if (!hay.includes(searchQ)) continue;
    }
    combined.push({ kind: "vital", sortKey: v.recorded_at || v.local_date, data: v });
  }
  for (const me of state.medEvents || []) {
    if (pendingDeletes.has(`med_event:${me.id}`)) continue;
    const isAdHocOrPrn = !me.regimen_id || String(me.schedule_slot || "").toLowerCase() === "prn";
    if (!isAdHocOrPrn) continue;
    const meDate = String(me.local_date || "").slice(0, 10);
    if (state.timelineStart && meDate < state.timelineStart) continue;
    if (state.timelineEnd && meDate > state.timelineEnd) continue;
    if (searchQ) {
      const hay = `${me.med_name || ""} ${me.dose || ""} ${me.notes || ""} prn medication ${meDate}`.toLowerCase();
      if (!hay.includes(searchQ)) continue;
    }
    combined.push({ kind: "med_event", sortKey: me.taken_at || me.local_date, data: me });
  }
  for (const tl of state.trackerLogs || []) {
    if (pendingDeletes.has(`tracker_log:${tl.id}`)) continue;
    const trk = trackersById.get(tl.tracker_id);
    if (!trk) continue;
    const tlDate = String(tl.local_date || "").slice(0, 10);
    if (state.timelineStart && tlDate < state.timelineStart) continue;
    if (state.timelineEnd && tlDate > state.timelineEnd) continue;
    if (searchQ) {
      const valTxt = formatTrackerValue(tl.value_num, trk);
      const hay = `${trk.label} ${trk.key} ${valTxt} ${tl.note || ""} tracker ${tlDate}`.toLowerCase();
      if (!hay.includes(searchQ)) continue;
    }
    combined.push({ kind: "tracker_log", sortKey: tl.occurred_at || tl.local_date, data: tl, tracker: trk });
  }
  combined.sort((a, b) => String(b.sortKey).localeCompare(String(a.sortKey)));

  const filtered = combined.filter((item) => {
    if (filt === "all") return true;
    if (filt === "vitals") return item.kind === "vital";
    if (filt === "tracker") return item.kind === "tracker_log";
    if (filt === "needs_review") return Boolean(item.data.needs_review);
    if (filt === "substances" || filt === "caffeine_alcohol") {
      return (
        (item.kind === "entry" &&
          (item.data.entry_type === "caffeine" ||
            item.data.entry_type === "alcohol" ||
            item.data.entry_type === "substance")) ||
        item.kind === "med_event"
      );
    }
    return item.kind === "entry" && item.data.entry_type === filt;
  });

  const footer = $("timeline-footer");
  const countLbl = $("timeline-count-label");
  const moreBtn = $("timeline-load-more-btn");

  if (!filtered.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent =
      searchQ || state.timelineStart || state.timelineEnd
        ? "No entries match your search/date filter."
        : "No matching entries yet.";
    list.append(p);
    if (footer) footer.hidden = true;
    return;
  }

  const seriesByDate = new Map();
  for (const d of state.dashboard?.series || []) {
    if (d?.date) seriesByDate.set(String(d.date).slice(0, 10), d);
  }

  const visibleItems = filtered.slice(0, state.timelineVisible);
  const grouped = [];
  const groupByDate = new Map();
  for (const item of visibleItems) {
    const dayDate = String(item.data.local_date || item.sortKey || "").slice(0, 10);
    let grp = groupByDate.get(dayDate);
    if (!grp) {
      grp = { date: dayDate, items: [] };
      groupByDate.set(dayDate, grp);
      grouped.push(grp);
    }
    grp.items.push(item);
  }

  for (const grp of grouped) {
    const section = document.createElement("section");
    section.className = "tl-day-group";
    section.setAttribute("aria-label", formatDayGroupHeading(grp.date));

    const header = document.createElement("header");
    header.className = "tl-day-header";
    const dayTitle = document.createElement("span");
    dayTitle.className = "tl-day-title";
    dayTitle.textContent = formatDayGroupHeading(grp.date);
    dayTitle.title = grp.date;
    header.append(dayTitle);

    const rollupTxt = buildDayRollupSummary(grp.date, grp.items, seriesByDate, prof);
    if (rollupTxt) {
      const rollup = document.createElement("span");
      rollup.className = "tl-day-rollup num";
      rollup.textContent = rollupTxt;
      header.append(rollup);
    }
    section.append(header);

    const rowsWrap = document.createElement("div");
    rowsWrap.className = "tl-day-rows";

    for (const item of grp.items) {
      const row = document.createElement("article");
      row.className = "timeline-row";

      const body = document.createElement("div");
      body.className = "timeline-card-body";

      if (item.kind === "entry") {
        const e = item.data;
        const head = document.createElement("div");
        head.className = "timeline-head";
        const headMain = document.createElement("div");
        headMain.className = "timeline-head-main";
        const typePill = createTimelineTypeBadge(e.entry_type, "entry");
        const title = document.createElement("strong");
        title.textContent = e.title;
        headMain.append(typePill, title);
        if (e.needs_review) {
          const nr = document.createElement("span");
          nr.className = "pill pill-warn";
          nr.textContent = "Needs Review";
          headMain.append(nr);
        }
        head.append(headMain);
        const shortTime = formatTimelineShortTime(e.occurred_at);
        if (shortTime) {
          const when = document.createElement("span");
          when.className = "muted num timeline-time";
          when.textContent = shortTime;
          when.title = (e.occurred_at || e.local_date).replace("T", " ");
          head.append(when);
        }
        body.append(head);

        // Stacked vertical 3-line rhythm: header+time, metrics summary, tags (plus optional note)
        const m = e.metrics || {};
        const metricBits = [];
        if (m.kcal) metricBits.push(`~${Math.round(m.kcal)} kcal`);
        if (m.protein_g) metricBits.push(`~${Math.round(m.protein_g)}g protein`);
        if (m.fiber_g) metricBits.push(`~${Math.round(m.fiber_g)}g fiber`);
        if (m.sodium_mg) metricBits.push(`~${Math.round(m.sodium_mg)}mg sodium`);
        if (m.duration_min) metricBits.push(`${Math.round(m.duration_min)} min`);
        if (m.distance_mi) metricBits.push(formatDistance(m.distance_mi, prof));
        if (m.active_kcal) metricBits.push(`${Math.round(m.active_kcal)} active kcal`);
        if (m.avg_hr) metricBits.push(`${Math.round(m.avg_hr)} avg HR`);
        if (m.caffeine_mg) metricBits.push(`~${Math.round(m.caffeine_mg)} mg caffeine`);
        if (m.std_drinks) {
          const drinks = Number(m.std_drinks);
          metricBits.push(`${m.std_drinks} ${drinks === 1 ? "std drink" : "std drinks"}`);
        }
        if (m.dose_mg) metricBits.push(`${m.dose_mg} mg`);
        if (m.amount) metricBits.push(`${m.amount}${m.unit ? ` ${m.unit}` : ""}`);
        if (m.severity_1_5) metricBits.push(`severity ${m.severity_1_5}/5`);

        const cleanTags = formatTimelineTags(e.tags, e.entry_type);
        if (metricBits.length || cleanTags.length) {
          const sub = document.createElement("div");
          sub.className = "timeline-sub";
          if (metricBits.length) {
            const mEl = document.createElement("div");
            mEl.className = "timeline-metrics num";
            mEl.textContent = metricBits.join(" · ");
            sub.append(mEl);
          }
          if (cleanTags.length) {
            const tagsEl = document.createElement("div");
            tagsEl.className = "timeline-tags";
            tagsEl.textContent = cleanTags.join(" · ");
            sub.append(tagsEl);
          }
          body.append(sub);
        }

        if ((e.notes || "").trim()) {
          const noteEl = document.createElement("div");
          noteEl.className = "timeline-note";
          noteEl.textContent = e.notes.trim();
          body.append(noteEl);
        }

        if (e.entry_type === "symptom") {
          const triggers = buildSymptomTriggerFlags(grp.date, seriesByDate);
          const ctx = document.createElement("div");
          ctx.className = "tl-symptom-context";
          const ctxText = document.createElement("span");
          ctxText.className = "tl-trigger-summary num";
          ctxText.textContent = triggers.length
            ? `24h context: ${triggers.join(" · ")}`
            : "24h context: no high-risk flags logged";
          const analyzeBtn = document.createElement("button");
          analyzeBtn.type = "button";
          analyzeBtn.className = "btn btn-ai btn-sm";
          const aLbl = document.createElement("span");
          aLbl.textContent = "Analyze triggers";
          analyzeBtn.append(tbIcon("robot"), aLbl);
          analyzeBtn.addEventListener("click", () => {
            openAdvisorWithPrompt(
              `Analyze potential triggers for my symptom "${e.title}" on ${grp.date}${m.severity_1_5 ? ` (severity ${m.severity_1_5}/5)` : ""}${triggers.length ? ` (24h context: ${triggers.join(", ")})` : ""}. Check my meals, caffeine, sodium, alcohol, sleep, and meds over the 24–48 hours before every occurrence of this symptom in Python.`,
            );
          });
          ctx.append(ctxText, analyzeBtn);
          body.append(ctx);
        }

        const handleDeleteEntry = () => {
          const snapshot = e;
          scheduleUndoableDelete({
            key: `entry:${e.id}`,
            label: `"${e.title}"`,
            deleteUrl: `/api/entries/${e.id}`,
            removeLocal: () => {
              state.entries = state.entries.filter((x) => x.id !== e.id);
              renderTimeline();
            },
            restoreLocal: () => {
              if (!state.entries.some((x) => x.id === snapshot.id)) {
                state.entries = [snapshot, ...state.entries];
              }
              renderTimeline();
            },
            onCommitted: () => loadAllData(),
          });
        };

        /** @type {import("toolbox-ui").CardPrimaryAction[]} */
        const primaryActions = [];
        /** @type {import("toolbox-ui").ActionMenuItem[]} */
        const overflowActions = [];

        if (e.needs_review) {
          primaryActions.push(
            {
              label: "Approve",
              icon: "check",
              variant: "primary",
              onClick: async (_ev, btn) => {
                btn.disabled = true;
                try {
                  await apiJson(`/api/entries/${e.id}`, {
                    method: "PATCH",
                    body: JSON.stringify({ needs_review: false }),
                  });
                  showToast(`Approved "${e.title}"`, { tone: "ok" });
                  await loadAllData();
                } catch (err) {
                  btn.disabled = false;
                  showToast(`Could not approve entry: ${err.message}`, { tone: "danger" });
                }
              },
            },
            {
              label: "Again",
              icon: "retry",
              title: `Log "${e.title}" again right now`,
              onClick: (_ev, btn) => quickLogEntryAgain(e, btn),
            },
          );
          overflowActions.push(
            {
              label: "Edit",
              icon: "edit",
              onSelect: () => openEditEntryDialog(e),
            },
            { divider: true },
            {
              label: "Delete",
              icon: "trash",
              tone: "danger",
              onSelect: handleDeleteEntry,
            },
          );
        } else {
          primaryActions.push(
            {
              label: "Again",
              icon: "retry",
              title: `Log "${e.title}" again right now`,
              onClick: (_ev, btn) => quickLogEntryAgain(e, btn),
            },
            {
              label: "Edit",
              icon: "edit",
              onClick: () => openEditEntryDialog(e),
            },
            {
              label: "Delete",
              icon: "trash",
              variant: "danger",
              onClick: handleDeleteEntry,
            },
          );
        }

        row.append(
          body,
          createCardActions({
            ariaLabel: `Actions for ${e.title}`,
            moreLabel: `More actions for ${e.title}`,
            primary: primaryActions,
            overflow: overflowActions,
          }),
        );
      } else if (item.kind === "med_event") {
        const me = item.data;
        const head = document.createElement("div");
        head.className = "timeline-head";
        const headMain = document.createElement("div");
        headMain.className = "timeline-head-main";
        const badge = createTimelineTypeBadge("prn_med", "entry");
        const labelText = `${me.med_name}${me.dose ? ` ${me.dose}` : ""}`.trim();
        const title = document.createElement("strong");
        title.textContent = labelText;
        headMain.append(badge, title);
        head.append(headMain);
        const shortTime = formatTimelineShortTime(me.taken_at);
        if (shortTime) {
          const when = document.createElement("span");
          when.className = "muted num timeline-time";
          when.textContent = shortTime;
          when.title = (me.taken_at || me.local_date).replace("T", " ");
          head.append(when);
        }
        body.append(head);

        if ((me.notes || "").trim()) {
          const noteEl = document.createElement("div");
          noteEl.className = "timeline-note";
          noteEl.textContent = me.notes.trim();
          body.append(noteEl);
        }

        row.append(
          body,
          createCardActions({
            ariaLabel: `Actions for ${labelText}`,
            primary: [
              {
                label: "Again",
                icon: "retry",
                title: `Log ${labelText} again right now`,
                onClick: (_ev, btn) =>
                  quickLogEntryAgain(
                    {
                      kind: "med_event",
                      regimen_id: me.regimen_id || null,
                      med_name: me.med_name,
                      dose: me.dose || "",
                      schedule_slot: me.schedule_slot || "prn",
                      title: labelText,
                    },
                    btn,
                  ),
              },
              {
                label: "Edit",
                icon: "edit",
                onClick: () => openEditMedEventDialog(me),
              },
              {
                label: "Delete",
                icon: "trash",
                variant: "danger",
                onClick: () => {
                  const snapshot = me;
                  scheduleUndoableDelete({
                    key: `med_event:${me.id}`,
                    label: `"${labelText}"`,
                    deleteUrl: `/api/med-events/${me.id}`,
                    removeLocal: () => {
                      state.medEvents = state.medEvents.filter((x) => x.id !== me.id);
                      renderTimeline();
                    },
                    restoreLocal: () => {
                      if (!state.medEvents.some((x) => x.id === snapshot.id)) {
                        state.medEvents = [snapshot, ...state.medEvents];
                      }
                      renderTimeline();
                    },
                    onCommitted: () => loadAllData(),
                  });
                },
              },
            ],
          }),
        );
      } else if (item.kind === "tracker_log") {
        const tl = item.data;
        const trk = item.tracker;
        const head = document.createElement("div");
        head.className = "timeline-head";
        const headMain = document.createElement("div");
        headMain.className = "timeline-head-main";
        const badge = createTimelineTypeBadge("tracker", "entry");
        const valText = formatTrackerValue(tl.value_num, trk);
        const title = document.createElement("strong");
        title.className = "num";
        title.textContent = `${trk.label}: ${valText}`;
        headMain.append(badge, title);
        head.append(headMain);
        const shortTime = formatTimelineShortTime(tl.occurred_at);
        if (shortTime) {
          const when = document.createElement("span");
          when.className = "muted num timeline-time";
          when.textContent = shortTime;
          when.title = (tl.occurred_at || tl.local_date).replace("T", " ");
          head.append(when);
        }
        body.append(head);

        if ((tl.note || "").trim()) {
          const noteEl = document.createElement("div");
          noteEl.className = "timeline-note";
          noteEl.textContent = tl.note.trim();
          body.append(noteEl);
        }

        row.append(
          body,
          createCardActions({
            ariaLabel: `Actions for ${trk.label} reading`,
            primary: [
              {
                label: "Edit",
                icon: "edit",
                onClick: () => openEditTrackerLogDialog(tl, trk),
              },
              {
                label: "Delete",
                icon: "trash",
                variant: "danger",
                onClick: () => {
                  const snapshot = tl;
                  scheduleUndoableDelete({
                    key: `tracker_log:${tl.id}`,
                    label: `${trk.label} (${valText})`,
                    deleteUrl: `/api/tracker-logs/${tl.id}`,
                    removeLocal: () => {
                      state.trackerLogs = state.trackerLogs.filter((x) => x.id !== tl.id);
                      renderTimeline();
                    },
                    restoreLocal: () => {
                      if (!state.trackerLogs.some((x) => x.id === snapshot.id)) {
                        state.trackerLogs = [snapshot, ...state.trackerLogs];
                      }
                      renderTimeline();
                    },
                    onCommitted: () => loadAllData(),
                  });
                },
              },
            ],
          }),
        );
      } else {
        const v = item.data;
        const head = document.createElement("div");
        head.className = "timeline-head";
        const headMain = document.createElement("div");
        headMain.className = "timeline-head-main";
        const pill = createTimelineTypeBadge(v.vital_type, "vital");
        const summary = document.createElement("strong");
        summary.className = "num";
        if (v.vital_type === "weight") {
          summary.textContent = `${formatWeight(v.weight_lb, prof)}${v.body_fat_pct ? ` (${v.body_fat_pct}% BF)` : ""}`;
        } else if (v.vital_type === "bp") {
          summary.textContent = formatBpReading(v.systolic, v.diastolic, v.pulse);
        } else if (v.vital_type === "sleep") {
          summary.textContent = formatSleepSummary(v);
        }
        headMain.append(pill, summary);
        if (v.needs_review) {
          const nr = document.createElement("span");
          nr.className = "pill pill-warn";
          nr.textContent = "Needs Review";
          headMain.append(nr);
        }
        head.append(headMain);
        const shortTime = formatTimelineShortTime(v.recorded_at);
        if (shortTime) {
          const when = document.createElement("span");
          when.className = "muted num timeline-time";
          when.textContent = shortTime;
          when.title = (v.recorded_at || v.local_date).replace("T", " ");
          head.append(when);
        }
        body.append(head);

        if ((v.notes || "").trim()) {
          const noteEl = document.createElement("div");
          noteEl.className = "timeline-note";
          noteEl.textContent = v.notes.trim();
          body.append(noteEl);
        }

        const vitalLabel = formatTimelineTypeLabel(v.vital_type);
        /** @type {import("toolbox-ui").CardPrimaryAction[]} */
        const vitalActions = [
          {
            label: "Edit",
            icon: "edit",
            onClick: () => openEditVitalDialog(v),
          },
          {
            label: "Delete",
            icon: "trash",
            variant: "danger",
            onClick: () => {
              const snapshot = v;
              scheduleUndoableDelete({
                key: `vital:${v.id}`,
                label: `${vitalLabel} (${v.local_date})`,
                deleteUrl: `/api/vitals/${v.id}`,
                removeLocal: () => {
                  state.vitals = state.vitals.filter((x) => x.id !== v.id);
                  renderTimeline();
                },
                restoreLocal: () => {
                  if (!state.vitals.some((x) => x.id === snapshot.id)) {
                    state.vitals = [snapshot, ...state.vitals];
                  }
                  renderTimeline();
                },
                onCommitted: () => loadAllData(),
              });
            },
          },
        ];

        row.append(
          body,
          createCardActions({
            ariaLabel: `Actions for ${vitalLabel}`,
            primary: vitalActions,
          }),
        );
      }
      rowsWrap.append(row);
    }
    section.append(rowsWrap);
    list.append(section);
  }

  const canLoadMoreServer =
    (state.entries.length >= state.timelineLimit || state.vitals.length >= state.timelineLimit) &&
    state.timelineLimit < 1000;
  const hasMore = filtered.length > visibleItems.length || canLoadMoreServer;
  if (footer && countLbl && moreBtn) {
    countLbl.textContent = `Showing ${visibleItems.length} of ${filtered.length}${canLoadMoreServer ? "+" : ""} items`;
    moreBtn.hidden = !hasMore;
    footer.hidden = filtered.length <= 60 && !hasMore;
  }
}
