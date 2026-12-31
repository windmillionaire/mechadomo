import { makeUiIcon, scrollIntoViewSafe } from "toolbox-ui";
import { renderDayArcRibbon } from "../../charts.js";
import { apiJson } from "../api.js";
import { $, setCountPill, showToast } from "../dom.js";
import {
  MED_EVENT_TEXT,
  detectClientTimezone,
  formatClock,
  formatMedEventPill,
  formatPostDoseDelta,
  isStimulantMed,
  localDateIso,
  localTimeHHMM,
  medEventBadgeClass,
  prettyShortDate,
  pulseMedEventsList,
  pulseTimeOfDayBucket,
  pulseTimestampMs,
  shiftDate,
  shortTzAbbr,
} from "../format.js";
import { removeOfflineActions, updateOfflineBadge } from "../offline.js";
import { actions, facetSpec, facetSpecAt, refs, state, tagLabelFor } from "../state.js";
import { renderPulseMedControls } from "./med_controls.js";

export function hasActiveTimelineFilters() {
  const f = state.timelineFilter;
  return Boolean(
    f.query.trim() ||
      f.crash ||
      f.lowFocus ||
      f.lowMood ||
      f.timeOfDay ||
      f.medKey ||
      f.tag ||
      f.activity,
  );
}

export async function ensureTimelineRangePulses(force = false) {
  const days = Math.max(1, Math.min(90, Number(state.timelineFilter.days) || 30));
  if (!force) {
    if (state.timelineRangePulses !== null && state.timelineRangeLoadedDays === days) {
      return;
    }
    if (state.timelineRangeLoading && state.timelineRangeLoadingDays === days) {
      return;
    }
  }
  const seq = ++refs.timelineFetchSeq;
  state.timelineRangeLoading = true;
  state.timelineRangeLoadingDays = days;
  try {
    const res = await apiJson(
      `/api/pulses?days=${days}&today=${encodeURIComponent(localDateIso())}`,
    );
    if (seq !== refs.timelineFetchSeq) return;
    state.timelineRangePulses = Array.isArray(res.pulses) ? res.pulses : [];
    state.timelineRangeLoadedDays = days;
  } catch {
    if (seq !== refs.timelineFetchSeq) return;
    state.timelineRangePulses = state.dashboard?.today_pulses || [];
    state.timelineRangeLoadedDays = days;
  } finally {
    if (seq === refs.timelineFetchSeq) {
      state.timelineRangeLoading = false;
      state.timelineRangeLoadingDays = 0;
      renderTodayMoments();
    }
  }
}

export function clearTimelineFilters() {
  state.timelineFilter = {
    query: "",
    days: state.timelineFilter.days || 30,
    crash: false,
    lowFocus: false,
    lowMood: false,
    timeOfDay: "",
    medKey: "",
    tag: "",
    activity: "",
  };
  renderTodayMoments();
}

export async function jumpToDateOnLog(isoDate) {
  if (!isoDate) return;
  state.selectedDate = isoDate;
  if (hasActiveTimelineFilters()) {
    clearTimelineFilters();
  }
  actions.switchTab("log");
  const disc = $("timeline-disclosure");
  if (disc) disc.open = true;
  await actions.loadDashboard();
  scrollIntoViewSafe($("timeline-disclosure"), { behavior: "smooth", block: "start" });
}

export async function drillDownTimelineFromPatterns(patch = {}) {
  const winDays = [7, 30, 60, 90].includes(state.windowDays)
    ? state.windowDays
    : state.windowDays <= 14
      ? 30
      : 60;
  state.timelineFilter = {
    query: "",
    days: winDays,
    crash: false,
    lowFocus: false,
    lowMood: false,
    timeOfDay: "",
    medKey: "",
    tag: "",
    activity: "",
    ...patch,
  };
  if (patch.activity && !patch.query) {
    state.timelineFilter.query = patch.activity;
  }
  actions.switchTab("log");
  const disc = $("timeline-disclosure");
  if (disc) disc.open = true;
  scrollIntoViewSafe($("timeline-disclosure"), { behavior: "smooth", block: "start" });
  state.timelineRangePulses = null;
  const fetchPromise = ensureTimelineRangePulses(true);
  renderTodayMoments();
  await fetchPromise;
}

function buildDoseLookupByDate(pulses) {
  const map = new Map();
  for (const p of pulses || []) {
    const day = String(p.local_date || "").slice(0, 10);
    const ms = pulseTimestampMs(p);
    if (!day || ms == null) continue;
    const label = formatClock(p.time_label) || formatClock(localTimeHHMM(new Date(ms)));
    for (const ev of pulseMedEventsList(p)) {
      if (ev.event !== "took_med") continue;
      if (!map.has(day)) {
        map.set(day, { stimDoses: [], allDoses: [], byMedId: new Map() });
      }
      const rec = map.get(day);
      const entry = { ms, label, medName: ev.med_name || "", medId: ev.med_id || "" };
      rec.allDoses.push(entry);
      const medObj =
        ev.med_id && (state.medications || []).find((m) => m.id === ev.med_id);
      if (ev.med_type === "stimulant" || isStimulantMed(medObj)) {
        rec.stimDoses.push(entry);
      }
      if (ev.med_id) {
        const arr = rec.byMedId.get(ev.med_id) || [];
        arr.push(entry);
        rec.byMedId.set(ev.med_id, arr);
      }
    }
  }
  for (const rec of map.values()) {
    rec.allDoses.sort((a, b) => a.ms - b.ms);
    rec.stimDoses.sort((a, b) => a.ms - b.ms);
    for (const arr of rec.byMedId.values()) arr.sort((a, b) => a.ms - b.ms);
  }
  return map;
}

function postDoseStampForPulse(item, doseLookup) {
  const day = String(item?.local_date || "").slice(0, 10);
  const itemMs = pulseTimestampMs(item);
  if (!day || itemMs == null) return null;
  const rec = doseLookup.get(day);
  if (!rec) return null;

  let candidates = null;
  const itemEvs = pulseMedEventsList(item);
  for (const ev of itemEvs) {
    if (ev.event !== "took_med" && ev.med_id && rec.byMedId.has(ev.med_id)) {
      candidates = rec.byMedId.get(ev.med_id);
      break;
    }
  }
  if (!candidates) {
    candidates = rec.stimDoses.length ? rec.stimDoses : rec.allDoses;
  }
  if (!candidates || !candidates.length) return null;

  const prior = candidates.find((d) => itemMs - d.ms >= 6 * 60_000);
  if (!prior) return null;
  const diffHours = (itemMs - prior.ms) / 3600_000;
  const text = formatPostDoseDelta(diffHours);
  if (!text) return null;
  return { text, dose: prior };
}

function filterTimelinePulses(pulses) {
  const f = state.timelineFilter;
  const q = f.query.trim().toLowerCase();
  const actLower = f.activity.trim().toLowerCase();
  return (pulses || []).filter((p) => {
    const mevs = pulseMedEventsList(p);
    if (f.crash) {
      const isDrop =
        mevs.some((e) => e.event === "crash" || e.event === "wearing_off") ||
        (p.tags || []).includes("crash");
      if (!isDrop) return false;
    }
    if (f.lowFocus && p.focus !== 1) return false;
    if (f.lowMood && p.mood !== 1) return false;
    if (f.timeOfDay && pulseTimeOfDayBucket(p) !== f.timeOfDay) return false;
    if (f.medKey) {
      const matchedMed = mevs.some((e) => {
        if (f.medKey.startsWith("id:")) return e.med_id === f.medKey.slice(3);
        if (f.medKey.startsWith("name:")) return (e.med_name || "").toLowerCase() === f.medKey.slice(5);
        return false;
      });
      if (!matchedMed) return false;
    }
    if (f.tag && !(p.tags || []).includes(f.tag)) return false;
    if (actLower && String(p.activity || "").trim().toLowerCase() !== actLower) return false;
    if (q) {
      const hay = [
        p.note || "",
        p.activity || "",
        p.med_name || "",
        p.local_date || "",
        ...mevs.map((e) => `${e.med_name} ${MED_EVENT_TEXT[e.event] || e.event}`),
        ...(p.tags || []).map((slug) => `${slug} ${tagLabelFor(slug)}`),
      ]
        .join(" ")
        .toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function pulsesForSelectedDate() {
  const serverPulses = (state.dashboard?.today_pulses || []).filter(
    (p) => !state.pendingDeletes.pulses.has(p.id),
  );
  const serverClientIds = new Set(serverPulses.map((p) => p.client_id).filter(Boolean));
  const queuedPulses = (state.pendingOfflineActions || [])
    .filter(
      (a) =>
        a.kind === "pulse" &&
        a.payload?.local_date === state.selectedDate &&
        !serverClientIds.has(a.client_id),
    )
    .map((a) => ({
      ...a.payload,
      id: a.client_id,
      _offlineQueued: true,
      _clientId: a.client_id,
    }));
  return [...serverPulses, ...queuedPulses];
}

function fmtArcHour12(hInt) {
  const hh = ((hInt % 24) + 24) % 24;
  const ampm = hh >= 12 ? "PM" : "AM";
  const h12 = hh % 12 || 12;
  return `${h12}:00 ${ampm}`;
}

export function renderDayArc() {
  const card = $("day-arc-card");
  const chartWrap = $("day-arc-chart-wrap");
  const inspector = $("day-arc-inspector");
  const legendEl = $("day-arc-legend");
  if (!card || !chartWrap || !inspector || !legendEl) return;

  const todayIso = localDateIso();
  const isToday = state.selectedDate === todayIso;
  const dayPulses = pulsesForSelectedDate();
  const doseLookup = buildDoseLookupByDate(dayPulses);
  const nowDt = new Date();
  const nowHour = nowDt.getHours() + nowDt.getMinutes() / 60;

  if (state.selectedArcPulseId && !dayPulses.some((p) => p.id === state.selectedArcPulseId)) {
    state.selectedArcPulseId = "";
  }
  if (!state.selectedArcPulseId && state.selectedArcBackfillHour == null && dayPulses.length) {
    const latest = [...dayPulses].sort((a, b) =>
      String(b.occurred_at || b.time_label || "").localeCompare(String(a.occurred_at || a.time_label || "")),
    )[0];
    if (latest) state.selectedArcPulseId = latest.id;
  }

  const headEl = $("day-arc-heading");
  if (headEl) headEl.textContent = isToday ? "Today's Day-Arc" : "Day-Arc";
  const dateLbl = $("day-arc-date-label");
  if (dateLbl) dateLbl.textContent = prettyShortDate(state.selectedDate);

  const analytics = state.dashboard?.analytics || {};
  const meta = renderDayArcRibbon(chartWrap, {
    pulses: dayPulses,
    isToday,
    nowHour: isToday ? nowHour : null,
    postDoseCurve: analytics.post_dose_curve || null,
    crashFingerprint: analytics.crash_fingerprint || null,
    avgHoursToDrop: analytics.med_comparison?.avg_hours_to_drop ?? null,
    facetLabels: state.facetConfig?.facets,
    medications: state.medications || [],
    hiddenSeries: state.arcHiddenSeries,
    selectedPulseId: state.selectedArcPulseId,
    selectedBackfillHour: state.selectedArcBackfillHour,
    onSelectPulse: (pid) => {
      state.selectedArcPulseId = pid;
      if (state.selectedArcBackfillHour != null) {
        actions.cancelArcBackfill();
      } else {
        renderDayArc();
      }
      renderTodayMoments();
    },
    onSelectBackfillHour: (hr) => {
      actions.openBackfillForHour(state.selectedDate, hr);
    },
  });

  // Live contextual status badge
  const badge = $("day-arc-live-badge");
  if (badge) {
    badge.hidden = false;
    if (isToday) {
      const nowTxt = formatClock(localTimeHHMM(nowDt));
      if (meta.dropBand && nowHour >= meta.dropBand.lo - 0.5 && nowHour <= meta.dropBand.hi) {
        badge.className = "badge badge-warn num";
        badge.textContent = `Now ${nowTxt} · In ${meta.dropBand.relLabel} drop zone`;
      } else if (meta.peakBand && nowHour >= meta.peakBand.lo && nowHour <= meta.peakBand.hi) {
        badge.className = "badge badge-accent num";
        badge.textContent = `Now ${nowTxt} · Peak window (${meta.peakBand.relLabel})`;
      } else if (dayPulses.length > 0) {
        badge.className = "badge num";
        badge.textContent = `Now ${nowTxt} · ${dayPulses.length} ${dayPulses.length === 1 ? "entry" : "entries"}`;
      } else {
        badge.className = "badge num";
        badge.textContent = `Now ${nowTxt}`;
      }
    } else {
      badge.className = "badge num";
      badge.textContent = dayPulses.length
        ? `${dayPulses.length} ${dayPulses.length === 1 ? "entry" : "entries"}`
        : "No entries";
    }
  }

  // 1-line Inspector Bar
  inspector.replaceChildren();
  if (state.selectedArcBackfillHour != null) {
    inspector.className = "arc-inspector is-backfill";
    const left = document.createElement("div");
    left.className = "arc-inspector-left";
    const tm = document.createElement("strong");
    tm.className = "num";
    tm.textContent = fmtArcHour12(state.selectedArcBackfillHour);
    const msg = document.createElement("span");
    msg.textContent = "Backfill slot selected — tap ratings above and press Record.";
    left.append(tm, msg);

    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "inline-link-btn arc-inspector-action";
    cancelBtn.textContent = "Cancel backfill";
    cancelBtn.addEventListener("click", () => actions.cancelArcBackfill());
    inspector.append(left, cancelBtn);
  } else {
    inspector.className = "arc-inspector";
    const selPulse = dayPulses.find((p) => p.id === state.selectedArcPulseId) || null;
    const left = document.createElement("div");
    left.className = "arc-inspector-left";

    if (selPulse) {
      const tm = document.createElement("strong");
      tm.className = "num";
      tm.textContent = formatClock(selPulse.time_label) || "Logged";
      left.append(tm);

      const postDose = postDoseStampForPulse(selPulse, doseLookup);
      if (postDose) {
        const pd = document.createElement("span");
        pd.className = "badge post-dose-badge num";
        pd.textContent = postDose.text;
        left.append(pd);
      }

      for (const mev of pulseMedEventsList(selPulse).slice(0, 2)) {
        const mb = document.createElement("span");
        mb.className = medEventBadgeClass(mev.event);
        mb.textContent = formatMedEventPill(mev);
        left.append(mb);
      }

      const bits = [];
      const occAt = selPulse.occurred_at || "";
      if (selPulse.focus) {
        const sp = facetSpecAt("focus", occAt);
        bits.push(`${sp.label} ${sp.options?.[String(selPulse.focus)] || selPulse.focus}`);
      }
      if (selPulse.mood) {
        const sp = facetSpecAt("mood", occAt);
        bits.push(`${sp.label} ${sp.options?.[String(selPulse.mood)] || selPulse.mood}`);
      }
      if (selPulse.energy) {
        const sp = facetSpecAt("energy", occAt);
        bits.push(`${sp.label} ${sp.options?.[String(selPulse.energy)] || selPulse.energy}`);
      }
      if (bits.length) {
        const spEl = document.createElement("span");
        spEl.textContent = bits.join(" · ");
        left.append(spEl);
      }
      if (selPulse.tags?.length) {
        const tg = document.createElement("span");
        tg.className = "muted tiny";
        tg.textContent = selPulse.tags.slice(0, 3).map(tagLabelFor).join(", ");
        left.append(tg);
      }

      const viewBtn = document.createElement("button");
      viewBtn.type = "button";
      viewBtn.className = "inline-link-btn arc-inspector-action";
      viewBtn.textContent = "Show in entries";
      viewBtn.addEventListener("click", () => {
        const disc = $("timeline-disclosure");
        if (disc) disc.open = true;
        renderTodayMoments();
        const cardEl = document.querySelector(
          `#today-moments-list [data-pulse-id="${CSS.escape(selPulse.id)}"]`,
        );
        if (cardEl) scrollIntoViewSafe(cardEl, { behavior: "smooth", block: "nearest" });
      });
      inspector.append(left, viewBtn);
    } else {
      const msg = document.createElement("span");
      msg.className = "muted tiny";
      msg.textContent = "Select any hour on the rail to backfill a missed check-in.";
      left.append(msg);
      inspector.append(left);
    }
  }

  // Legend (dimension items are clickable toggles so any line can be soloed or hidden)
  legendEl.replaceChildren();
  const fSpec = facetSpec("focus");
  const mSpec = facetSpec("mood");
  const eSpec = facetSpec("energy");

  const seriesItems = [];
  if (fSpec.enabled !== false) seriesItems.push(["focus", "swatch-focus", fSpec.label]);
  if (mSpec.enabled !== false) seriesItems.push(["mood", "swatch-mood", mSpec.label]);
  if (eSpec.enabled !== false) seriesItems.push(["energy", "swatch-energy", eSpec.label]);

  for (const [key, cls, text] of seriesItems) {
    const isHidden = state.arcHiddenSeries.has(key);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `legend-item legend-toggle${isHidden ? " is-off" : ""}`;
    btn.setAttribute("aria-pressed", String(!isHidden));
    btn.title = isHidden ? `Show ${text} line` : `Hide ${text} line`;
    const sw = document.createElement("span");
    sw.className = `legend-swatch ${cls}`;
    btn.append(sw, document.createTextNode(text));
    btn.addEventListener("click", () => {
      if (state.arcHiddenSeries.has(key)) state.arcHiddenSeries.delete(key);
      else state.arcHiddenSeries.add(key);
      renderDayArc();
    });
    legendEl.append(btn);
  }

  const staticItems = [];
  if (meta.hasDose) staticItems.push(["swatch-med", "Med taken"]);
  if (meta.hasWearOffDrops) staticItems.push(["swatch-wearoff", "Wear-off"]);
  if (meta.hasCrashDrops) staticItems.push(["swatch-crash", "Crash"]);
  if (meta.peakBand) staticItems.push(["swatch-arc-peak", `Observed peak (+${meta.peakBand.relLabel})`]);
  if (meta.dropBand) staticItems.push(["swatch-arc-drop", `Typical drop (${meta.dropBand.relLabel})`]);

  for (const [cls, text] of staticItems) {
    const span = document.createElement("span");
    span.className = "legend-item";
    const sw = document.createElement("span");
    sw.className = `legend-swatch ${cls}`;
    span.append(sw, document.createTextNode(text));
    legendEl.append(span);
  }
  const attr = document.createElement("span");
  attr.className = "muted tiny arc-legend-attr";
  attr.textContent =
    meta.peakBand || meta.dropBand
      ? `Derived from your ${state.windowDays}d logs`
      : "Tap any hour to backfill";
  legendEl.append(attr);
}

function renderTodayCheckinSummary(isFiltered) {
  const box = $("today-checkin-summary");
  if (!box) return;
  box.replaceChildren();
  if (isFiltered) {
    box.hidden = true;
    return;
  }
  const log = state.dashboard?.today_log;
  const matchesSelected = log && String(log.local_date || "").slice(0, 10) === state.selectedDate;
  const noteText = matchesSelected ? String(log.note || "").trim() : "";
  const tags = matchesSelected && Array.isArray(log.context_tags) ? log.context_tags : [];
  if (!noteText && !tags.length) {
    box.hidden = true;
    return;
  }
  box.hidden = false;

  const head = document.createElement("div");
  head.className = "moment-head";
  const left = document.createElement("div");
  left.className = "moment-top";
  const badge = document.createElement("span");
  badge.className = "badge badge-accent";
  badge.textContent = "Daily Check-In";
  left.append(badge);
  if (tags.length) {
    const tagsTxt = document.createElement("span");
    tagsTxt.className = "muted tiny";
    tagsTxt.textContent = tags.map(tagLabelFor).join(" · ");
    left.append(tagsTxt);
  }
  const editBtn = document.createElement("button");
  editBtn.type = "button";
  editBtn.className = "btn btn-ghost btn-sm";
  const editSpan = document.createElement("span");
  editSpan.textContent = "Edit";
  editBtn.append(editSpan);
  editBtn.addEventListener("click", () => actions.openDailyCheckinDialog());
  head.append(left, editBtn);
  box.append(head);

  if (noteText) {
    const p = document.createElement("p");
    p.className = "moment-note";
    p.textContent = noteText;
    box.append(p);
  }
}

export function renderTodayMoments() {
  const list = $("today-moments-list");
  if (!list) return;
  list.replaceChildren();
  const ctxBar = $("timeline-context-bar");
  const ctxLabel = $("timeline-context-label");
  const isFiltered = hasActiveTimelineFilters();
  const isToday = state.selectedDate === localDateIso();

  renderTodayCheckinSummary(isFiltered);

  let allSourcePulses = [];
  if (isFiltered) {
    const wantedDays = Math.max(1, Math.min(90, Number(state.timelineFilter.days) || 30));
    if (state.timelineRangePulses === null || state.timelineRangeLoadedDays !== wantedDays) {
      const loading = document.createElement("p");
      loading.className = "muted small-note";
      loading.textContent = `Loading last ${wantedDays} days…`;
      list.append(loading);
      if (ctxBar && ctxLabel) {
        ctxLabel.textContent = `Filtering last ${wantedDays}d…`;
        ctxBar.hidden = false;
      }
      ensureTimelineRangePulses();
      return;
    }
    const serverPulses = (state.timelineRangePulses || []).filter(
      (p) => !state.pendingDeletes.pulses.has(p.id),
    );
    const serverClientIds = new Set(serverPulses.map((p) => p.client_id).filter(Boolean));
    const cutoffDate = shiftDate(localDateIso(), -(wantedDays - 1));
    const queuedPulses = (state.pendingOfflineActions || [])
      .filter(
        (a) =>
          a.kind === "pulse" &&
          String(a.payload?.local_date || "") >= cutoffDate &&
          !serverClientIds.has(a.client_id),
      )
      .map((a) => ({
        ...a.payload,
        id: a.client_id,
        _offlineQueued: true,
        _clientId: a.client_id,
      }));
    allSourcePulses = [...serverPulses, ...queuedPulses];
  } else {
    const serverPulses = (state.dashboard?.today_pulses || []).filter(
      (p) => !state.pendingDeletes.pulses.has(p.id),
    );
    const serverClientIds = new Set(serverPulses.map((p) => p.client_id).filter(Boolean));
    const queuedPulses = (state.pendingOfflineActions || [])
      .filter(
        (a) =>
          a.kind === "pulse" &&
          a.payload?.local_date === state.selectedDate &&
          !serverClientIds.has(a.client_id),
      )
      .map((a) => ({
        ...a.payload,
        id: a.client_id,
        _offlineQueued: true,
        _clientId: a.client_id,
      }));
    allSourcePulses = [...serverPulses, ...queuedPulses];
  }

  const doseLookup = buildDoseLookupByDate(allSourcePulses);
  const pulses = (isFiltered ? filterTimelinePulses(allSourcePulses) : allSourcePulses).sort((a, b) =>
    String(b.occurred_at || `${b.local_date || ""}T${b.time_label || ""}`).localeCompare(
      String(a.occurred_at || `${a.local_date || ""}T${a.time_label || ""}`),
    ),
  );

  const countPill = $("timeline-count-pill");
  if (countPill) {
    setCountPill(countPill, pulses.length);
  }

  if (ctxBar && ctxLabel) {
    if (isFiltered) {
      const f = state.timelineFilter;
      const filterDesc = [];
      if (f.crash) filterDesc.push("Crash / Wear-off");
      if (f.lowFocus) filterDesc.push(`${facetSpec("focus").options["1"]} ${facetSpec("focus").label}`);
      if (f.lowMood) filterDesc.push(`${facetSpec("mood").options["1"]} ${facetSpec("mood").label}`);
      if (f.timeOfDay) filterDesc.push(f.timeOfDay);
      if (f.tag) filterDesc.push(tagLabelFor(f.tag));
      if (f.activity) filterDesc.push(f.activity);
      ctxLabel.textContent = `${filterDesc.join(" · ") || "Filtered"} (last ${f.days}d) · ${pulses.length} ${pulses.length === 1 ? "entry" : "entries"}`;
      ctxBar.hidden = false;
    } else if (!isToday) {
      ctxLabel.textContent = `Viewing ${prettyShortDate(state.selectedDate)}`;
      ctxBar.hidden = false;
    } else {
      ctxBar.hidden = true;
    }
  }

  if (!pulses.length) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = isFiltered
      ? `No matching entries in the last ${state.timelineFilter.days} days.`
      : isToday
        ? "No entries recorded today yet."
        : "No entries logged for this day.";
    list.append(p);
    return;
  }

  for (const item of pulses) {
    const row = document.createElement("div");
    const isHighlighted = Boolean(state.selectedArcPulseId && item.id === state.selectedArcPulseId);
    row.className = [
      "moment-item",
      item._offlineQueued ? "is-offline-queued" : "",
      isHighlighted ? "is-highlighted" : "",
    ]
      .filter(Boolean)
      .join(" ");
    row.dataset.pulseId = item.id;

    const head = document.createElement("div");
    head.className = "moment-head";

    const top = document.createElement("div");
    top.className = "moment-top";

    if (isFiltered && item.local_date) {
      const dateBtn = document.createElement("button");
      dateBtn.type = "button";
      dateBtn.className = "moment-date-btn num";
      dateBtn.textContent = prettyShortDate(item.local_date);
      dateBtn.title = "Open this day's entries";
      dateBtn.addEventListener("click", () => {
        clearTimelineFilters();
        jumpToDateOnLog(item.local_date);
      });
      top.append(dateBtn);
    }

    const tm = document.createElement("span");
    tm.className = "moment-time";
    tm.textContent = formatClock(item.time_label) || "Logged";
    top.append(tm);

    const viewTz = state.dashboard?.effective_timezone || detectClientTimezone();
    if (item.tz && viewTz && item.tz !== viewTz) {
      const tzChip = document.createElement("span");
      tzChip.className = "badge";
      tzChip.textContent = shortTzAbbr(item.tz, item.occurred_at);
      tzChip.title = `Logged in ${item.tz} (viewing in ${viewTz})`;
      top.append(tzChip);
    }

    const postDose = postDoseStampForPulse(item, doseLookup);
    if (postDose) {
      const pd = document.createElement("span");
      pd.className = "badge post-dose-badge num";
      pd.textContent = postDose.text;
      pd.title = `Time after ${postDose.dose.medName || "dose"} (${postDose.dose.label})`;
      top.append(pd);
    }

    if (item._offlineQueued) {
      const q = document.createElement("span");
      q.className = "badge badge-warn";
      q.textContent = "Queued Offline";
      top.append(q);
    }

    for (const mev of pulseMedEventsList(item)) {
      const b = document.createElement("span");
      b.className = medEventBadgeClass(mev.event);
      b.textContent = formatMedEventPill(mev);
      top.append(b);
    }

    const rowActions = document.createElement("div");
    rowActions.className = "moment-actions";

    if (!item._offlineQueued) {
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-sm";
      const editSpan = document.createElement("span");
      editSpan.textContent = "Edit";
      editBtn.append(editSpan);
      editBtn.addEventListener("click", () => actions.openEditPulseDialog(item));
      rowActions.append(editBtn);
    }

    const del = document.createElement("button");
    del.type = "button";
    del.className = "btn-icon btn-icon-ghost btn-icon-danger";
    del.ariaLabel = item._offlineQueued ? "Remove queued entry" : "Remove entry";
    del.append(makeUiIcon("close"));
    del.addEventListener("click", async () => {
      if (item._offlineQueued) {
        await removeOfflineActions([item._clientId]);
        await updateOfflineBadge();
        renderDayArc();
        renderTodayMoments();
        renderPulseMedControls();
        showToast("Removed queued entry");
        return;
      }
      state.pendingDeletes.pulses.add(item.id);
      renderDayArc();
      renderTodayMoments();
      renderPulseMedControls();
      showToast("Entry removed", {
        tone: "warm",
        onUndo: () => {
          state.pendingDeletes.pulses.delete(item.id);
          renderDayArc();
          renderTodayMoments();
          renderPulseMedControls();
        },
        onCommit: async () => {
          try {
            await fetch(`/api/pulses/${item.id}`, {
              method: "DELETE",
              credentials: "same-origin",
              keepalive: true,
            });
            state.pendingDeletes.pulses.delete(item.id);
            state.timelineRangePulses = null;
            await actions.loadDashboard();
          } catch (err) {
            state.pendingDeletes.pulses.delete(item.id);
            renderDayArc();
            renderTodayMoments();
            showToast(err.message || "Failed to delete entry", { tone: "danger" });
          }
        },
      });
    });

    rowActions.append(del);
    head.append(top, rowActions);
    row.append(head);

    const facetItems = [];
    const occAt = item.occurred_at || "";
    if (item.focus) {
      const sp = facetSpecAt("focus", occAt);
      facetItems.push([sp.label, sp.options?.[String(item.focus)] || String(item.focus), item.focus]);
    }
    if (item.mood) {
      const sp = facetSpecAt("mood", occAt);
      facetItems.push([sp.label, sp.options?.[String(item.mood)] || String(item.mood), item.mood]);
    }
    if (item.energy) {
      const sp = facetSpecAt("energy", occAt);
      facetItems.push([sp.label, sp.options?.[String(item.energy)] || String(item.energy), item.energy]);
    }
    if (facetItems.length) {
      const facetsEl = document.createElement("div");
      facetsEl.className = "moment-facets";
      facetItems.forEach(([label, valText, rawScore]) => {
        const pair = document.createElement("span");
        pair.className = "moment-facet-pair";
        const k = document.createElement("span");
        k.className = "muted";
        k.textContent = `${label} `;
        const v = document.createElement("strong");
        v.className = rawScore === 1 ? "facet-val facet-low" : "facet-val";
        v.textContent = valText;
        pair.append(k, v);
        facetsEl.append(pair);
      });
      row.append(facetsEl);
    }

    const metaPieces = [];
    if (item.activity) metaPieces.push(item.activity);
    for (const tag of item.tags || []) {
      metaPieces.push(tagLabelFor(tag));
    }
    if (metaPieces.length) {
      const metaEl = document.createElement("div");
      metaEl.className = "moment-meta";
      metaEl.textContent = metaPieces.join(" · ");
      row.append(metaEl);
    }

    if (item.note) {
      const note = document.createElement("p");
      note.className = "moment-note";
      note.textContent = item.note;
      row.append(note);
    }

    list.append(row);
  }
}

export function wireLogTimelineEvents() {
  const timelineDisc = $("timeline-disclosure");
  if (timelineDisc) {
    timelineDisc.open = window.matchMedia("(min-width: 681px)").matches;
  }

  $("timeline-context-reset-btn")?.addEventListener("click", () => {
    const wasOtherDate = state.selectedDate !== localDateIso();
    state.selectedDate = localDateIso();
    clearTimelineFilters();
    if (wasOtherDate) {
      actions.loadDashboard();
    }
  });
}
