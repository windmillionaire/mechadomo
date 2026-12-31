/* Health Tracker — Medications, Labs Table & Health Profile View */

import { disableAutofill, makeUiIcon, showToast, tbIcon } from "toolbox-ui";
import { renderMiniSparkline } from "../../charts.js";
import { openAdvisorWithPrompt } from "../advisor.js";
import { apiJson, loadAllData, scheduleUndoableDelete } from "../api.js";
import { $, addIsoDays, localIsoDate, setText } from "../dom.js";
import {
  currentProfile,
  formatLabFlagLabel,
  formatMedScheduleLabel,
  formatWeight,
  formatWeightDelta,
  getLabFlagToneClass,
  inferOutcomeLagDaysClient,
} from "../format.js";
import { openEditLabDialog, openEditMedDialog } from "../modals/editors.js";
import { CM_PER_IN, LB_PER_KG, LOWER_IS_BETTER_METRICS, METRIC_LABELS, pendingDeletes, state } from "../state.js";

export function buildLabRangeBar(lb) {
  const rawVal = lb?.value_num;
  if (rawVal === null || rawVal === undefined || Number.isNaN(Number(rawVal))) return null;
  const val = Number(rawVal);
  const hasLow = lb.ref_low !== null && lb.ref_low !== undefined && lb.ref_low !== "" && !Number.isNaN(Number(lb.ref_low));
  const hasHigh =
    lb.ref_high !== null && lb.ref_high !== undefined && lb.ref_high !== "" && !Number.isNaN(Number(lb.ref_high));
  if (!hasLow && !hasHigh) return null;

  const low = hasLow ? Number(lb.ref_low) : null;
  const high = hasHigh ? Number(lb.ref_high) : null;
  let scaleMin;
  let scaleMax;
  let zoneStart;
  let zoneEnd;

  if (hasLow && hasHigh && high > low) {
    const span = high - low;
    const pad = span * 0.35;
    scaleMin = Math.min(low - pad, val - span * 0.12);
    scaleMax = Math.max(high + pad, val + span * 0.12);
    zoneStart = low;
    zoneEnd = high;
  } else if (hasHigh) {
    const baseMax = high > 0 ? high * 1.45 : Math.abs(high) + 10;
    scaleMin = Math.min(0, val);
    scaleMax = Math.max(baseMax, val * 1.12);
    zoneStart = scaleMin;
    zoneEnd = high;
  } else {
    const baseMax = low > 0 ? low * 1.7 : Math.abs(low) + 10;
    scaleMin = Math.min(0, val);
    scaleMax = Math.max(baseMax, val * 1.15);
    zoneStart = low;
    zoneEnd = scaleMax;
  }

  const totalSpan = Math.max(0.0001, scaleMax - scaleMin);
  const pct = (v) => Math.max(3, Math.min(97, ((v - scaleMin) / totalSpan) * 100));
  const zLeft = Math.max(0, Math.min(100, ((zoneStart - scaleMin) / totalSpan) * 100));
  const zRight = Math.max(0, Math.min(100, ((zoneEnd - scaleMin) / totalSpan) * 100));
  const mPos = pct(val);

  const outLow = hasLow && val < low;
  const outHigh = hasHigh && val > high;
  const flagNorm = String(lb.flag || "").trim().toLowerCase();
  const tone =
    flagNorm === "abnormal" || flagNorm === "critical"
      ? "danger"
      : outLow || outHigh || flagNorm === "high" || flagNorm === "low" || flagNorm === "borderline"
        ? "warn"
        : "ok";

  const track = document.createElement("div");
  track.className = "lab-range-bar";
  track.dataset.tone = tone;
  track.setAttribute("role", "img");
  const refDesc = hasLow && hasHigh ? `${low} to ${high}` : hasHigh ? `under ${high}` : `over ${low}`;
  track.setAttribute("aria-label", `Value ${val}${lb.unit ? ` ${lb.unit}` : ""} vs reference ${refDesc}`);
  track.title = `${val}${lb.unit ? ` ${lb.unit}` : ""} (ref ${refDesc})`;

  const zone = document.createElement("span");
  zone.className = "lab-range-zone";
  zone.style.left = `${zLeft.toFixed(1)}%`;
  zone.style.width = `${Math.max(4, zRight - zLeft).toFixed(1)}%`;

  const marker = document.createElement("span");
  marker.className = "lab-range-marker";
  marker.style.left = `${mPos.toFixed(1)}%`;

  track.append(zone, marker);
  return track;
}

export function formatLabDelta(latest, prev) {
  if (!latest || !prev) return "";
  if (latest.value_num === null || latest.value_num === undefined || prev.value_num === null || prev.value_num === undefined) {
    return "";
  }
  const diff = Number(latest.value_num) - Number(prev.value_num);
  if (Number.isNaN(diff)) return "";
  const rounded = Math.abs(diff) >= 10 ? Math.round(diff) : Number(diff.toFixed(2));
  const sign = rounded > 0 ? "+" : "";
  return `${sign}${rounded}${latest.unit ? ` ${latest.unit}` : ""}`;
}

export function askAdvisorAboutLab(biomarker, draws) {
  const summaryLines = (draws || [])
    .slice(0, 6)
    .map((d) => {
      const v = d.value_text || (d.value_num != null ? String(d.value_num) : "—");
      const ref =
        d.ref_low != null && d.ref_high != null
          ? `ref ${d.ref_low}–${d.ref_high}`
          : d.ref_high != null
            ? `ref <${d.ref_high}`
            : d.ref_low != null
              ? `ref >${d.ref_low}`
              : "";
      return `${d.test_date}: ${v}${d.unit ? ` ${d.unit}` : ""}${ref ? ` (${ref})` : ""}${d.flag && d.flag !== "normal" ? ` [${d.flag}]` : ""}`;
    })
    .join("; ");
  openAdvisorWithPrompt(
    `Analyze my "${biomarker}" lab history (${summaryLines}). How does it trend relative to optimal/reference ranges, what lifestyle levers in my logs relate to it, and what should I ask my doctor?`,
  );
}

function fmtShortMonthDay(iso) {
  const s = String(iso || "").slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
  const [y, m, d] = s.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function diffIsoDays(startIso, endIso) {
  const a = String(startIso || "").slice(0, 10);
  const b = String(endIso || "").slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(a) || !/^\d{4}-\d{2}-\d{2}$/.test(b)) return null;
  const [ay, am, ad] = a.split("-").map(Number);
  const [by, bm, bd] = b.split("-").map(Number);
  const diff = Math.round((new Date(by, bm - 1, bd).getTime() - new Date(ay, am - 1, ad).getTime()) / 86400000);
  return Number.isFinite(diff) ? Math.max(0, diff) : null;
}

export function computeLabIntervalChanges(olderDate, newerDate, meds = [], interventions = []) {
  const start = String(olderDate || "").slice(0, 10);
  const end = String(newerDate || "").slice(0, 10);
  if (!start || !end || start >= end) return [];
  /** @type {string[]} */
  const events = [];

  for (const m of meds || []) {
    const mName = String(m.name || "").trim();
    if (!mName) continue;
    const mStart = String(m.started_on || "").slice(0, 10);
    const mEnd = String(m.ended_on || "").slice(0, 10);
    const steps = [...(m.dose_history || [])].sort((a, b) =>
      String(a.effective_on || "").localeCompare(String(b.effective_on || "")),
    );
    const parts = [];
    if (mStart && mStart > start && mStart <= end) {
      const initDose = steps[0]?.dose || m.dose || "";
      parts.push(`started ${fmtShortMonthDay(mStart)}${initDose ? ` (${initDose})` : ""}`);
    }
    for (let idx = 1; idx < steps.length; idx += 1) {
      const st = steps[idx];
      const eff = String(st.effective_on || "").slice(0, 10);
      if (eff && eff > start && eff <= end) {
        parts.push(`adjusted ${fmtShortMonthDay(eff)} (${st.dose || "new dose"})`);
      }
    }
    if (!m.active && mEnd && mEnd > start && mEnd <= end) {
      parts.push(`stopped ${fmtShortMonthDay(mEnd)}`);
    }
    if (parts.length) {
      events.push(`${mName} ${parts.join(" → ")}`);
    }
  }

  for (const iv of interventions || []) {
    const st = String(iv.status || "");
    if (!["testing", "playbook", "archived"].includes(st)) continue;
    const ivStart = String(iv.start_date || "").slice(0, 10);
    const gradDt = String(iv.graduated_at || "").slice(0, 10);
    if (ivStart && ivStart > start && ivStart <= end) {
      events.push(`${iv.title} started ${fmtShortMonthDay(ivStart)}`);
    } else if (st === "playbook" && gradDt && gradDt > start && gradDt <= end) {
      events.push(`${iv.title} graduated ${fmtShortMonthDay(gradDt)}`);
    }
  }
  return events;
}

export function renderLabsTable() {
  const labsEl = $("labs-list");
  labsEl.replaceChildren();
  const q = state.labsSearch.trim().toLowerCase();
  const abOnly = state.labsAbnormalOnly;
  const latestOnly = state.labsLatestOnly;

  const activeLabs = state.labs.filter((lb) => !pendingDeletes.has(`lab:${lb.id}`));

  const formatRefRange = (lb) => {
    const hasLow = lb.ref_low !== null && lb.ref_low !== undefined && lb.ref_low !== "";
    const hasHigh = lb.ref_high !== null && lb.ref_high !== undefined && lb.ref_high !== "";
    if (hasLow && hasHigh) return `${lb.ref_low}–${lb.ref_high}`;
    if (hasHigh) return `<${lb.ref_high}`;
    if (hasLow) return `>${lb.ref_low}`;
    return "—";
  };
  const makeLabActionWrap = (lb, allDraws = [lb]) => {
    const actWrap = document.createElement("div");
    actWrap.className = "lab-actions-group";
    if (lb.attachment_name) {
      const pdfLink = document.createElement("a");
      pdfLink.className = "btn btn-ghost btn-sm";
      pdfLink.href = `/api/labs/files/${encodeURIComponent(lb.attachment_name)}`;
      pdfLink.target = "_blank";
      pdfLink.rel = "noopener noreferrer";
      pdfLink.textContent = "PDF";
      pdfLink.title = "View saved lab report";
      actWrap.append(pdfLink);
    }
    const askBtn = document.createElement("button");
    askBtn.type = "button";
    askBtn.className = "btn btn-ai btn-sm";
    const askLabLbl = document.createElement("span");
    askLabLbl.textContent = "Analyze";
    askBtn.append(tbIcon("robot"), askLabLbl);
    askBtn.title = `Analyze ${lb.biomarker} in AI Advisor`;
    askBtn.addEventListener("click", () => askAdvisorAboutLab(lb.biomarker, allDraws));

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditLabDialog(lb));

    const del = document.createElement("button");
    del.type = "button";
    del.className = "btn-icon btn-icon-ghost btn-icon-danger";
    del.append(makeUiIcon("close"));
    del.setAttribute("aria-label", `Delete ${lb.biomarker}`);
    del.addEventListener("click", () => {
      const snapshot = lb;
      scheduleUndoableDelete({
        key: `lab:${lb.id}`,
        label: `${lb.biomarker} (${lb.test_date})`,
        deleteUrl: `/api/labs/${lb.id}`,
        removeLocal: () => {
          state.labs = state.labs.filter((x) => x.id !== lb.id);
          renderLabsTable();
        },
        restoreLocal: () => {
          if (!state.labs.some((x) => x.id === snapshot.id)) {
            state.labs = [snapshot, ...state.labs];
          }
          renderLabsTable();
        },
        onCommitted: () => loadAllData(),
      });
    });
    actWrap.append(askBtn, editBtn, del);
    return actWrap;
  };

  // Group by biomarker (sorted newest draw first)
  const groupedMap = new Map();
  for (const lb of activeLabs) {
    const key = String(lb.biomarker || "").trim().toLowerCase();
    if (!groupedMap.has(key)) groupedMap.set(key, []);
    groupedMap.get(key).push(lb);
  }
  for (const draws of groupedMap.values()) {
    draws.sort((a, b) => String(b.test_date || "").localeCompare(String(a.test_date || "")));
  }

  let rowsToRender;
  if (latestOnly) {
    rowsToRender = [];
    for (const [key, draws] of groupedMap.entries()) {
      const latest = draws[0];
      if (abOnly && (!latest.flag || latest.flag === "normal")) continue;
      if (q) {
        const hit = draws.some((d) =>
          `${d.biomarker || ""} ${d.panel_name || ""} ${d.notes || ""} ${d.test_date || ""}`.toLowerCase().includes(q),
        );
        if (!hit) continue;
      }
      rowsToRender.push({ key, latest, draws });
    }
    rowsToRender.sort(
      (a, b) =>
        String(b.latest.test_date || "").localeCompare(String(a.latest.test_date || "")) ||
        String(a.latest.panel_name || "").localeCompare(String(b.latest.panel_name || "")) ||
        String(a.latest.biomarker || "").localeCompare(String(b.latest.biomarker || "")),
    );
  } else {
    const flat = activeLabs.filter((lb) => {
      if (abOnly && (!lb.flag || lb.flag === "normal")) return false;
      if (q) {
        const hay = `${lb.biomarker || ""} ${lb.panel_name || ""} ${lb.notes || ""} ${lb.test_date || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    rowsToRender = flat.map((lb) => {
      const key = String(lb.biomarker || "").trim().toLowerCase();
      return { key, latest: lb, draws: groupedMap.get(key) || [lb] };
    });
  }

  if (!rowsToRender.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = state.labs.length ? "No lab results match your filter." : "No lab results yet.";
    labsEl.append(p);
    return;
  }

  const wrap = document.createElement("div");
  wrap.className = "table-wrapper stackable labs-table-wrapper";
  wrap.setAttribute("tabindex", "0");
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", "Lab results");
  const table = document.createElement("table");
  table.className = "labs-table";
  const thead = document.createElement("thead");
  const htr = document.createElement("tr");
  for (const h of ["Biomarker", "Date", "Panel", "Value", "Ref Range", "Flag", ""]) {
    const th = document.createElement("th");
    th.scope = "col";
    if (!h) {
      th.className = "lab-actions-col";
      const sr = document.createElement("span");
      sr.className = "visually-hidden";
      sr.textContent = "Actions";
      th.append(sr);
    } else {
      th.textContent = h;
    }
    htr.append(th);
  }
  thead.append(htr);
  const tbody = document.createElement("tbody");

  for (const item of rowsToRender) {
    const lb = item.latest;
    const draws = item.draws;
    const hasHistory = latestOnly && draws.length > 1;
    const isExpanded = hasHistory && state.expandedLabBiomarkers.has(item.key);
    const toggleExpand = () => {
      if (!hasHistory) return;
      if (state.expandedLabBiomarkers.has(item.key)) state.expandedLabBiomarkers.delete(item.key);
      else state.expandedLabBiomarkers.add(item.key);
      renderLabsTable();
    };

    const tr = document.createElement("tr");
    if (isExpanded) tr.className = "lab-row-expanded";

    const thBio = document.createElement("th");
    thBio.scope = "row";
    const bioHead = document.createElement("div");
    bioHead.className = "lab-bio-head";
    const bioName = document.createElement("span");
    bioName.className = "strong";
    bioName.textContent = lb.biomarker;
    bioHead.append(bioName);
    if (hasHistory) {
      const expBtn = document.createElement("button");
      expBtn.type = "button";
      expBtn.className = "lab-history-toggle num";
      expBtn.setAttribute("aria-expanded", String(isExpanded));
      const expLbl = document.createElement("span");
      expLbl.textContent = `${draws.length} draws`;
      expBtn.append(tbIcon(isExpanded ? "chevron-down" : "chevron-right", "sm"), expLbl);
      expBtn.title = isExpanded ? "Hide prior draws" : "Expand draw history";
      expBtn.addEventListener("click", toggleExpand);
      bioHead.append(expBtn);
    }
    thBio.append(bioHead);
    if (lb.notes) {
      const noteEl = document.createElement("div");
      noteEl.className = "muted lab-note";
      noteEl.textContent = lb.notes;
      thBio.append(noteEl);
    }

    const tdDate = document.createElement("td");
    tdDate.className = "num lab-date-cell";
    tdDate.dataset.label = "Date";
    tdDate.textContent = lb.test_date;

    const tdPanel = document.createElement("td");
    tdPanel.className = "muted";
    tdPanel.dataset.label = "Panel";
    tdPanel.textContent = lb.panel_name || "General";

    const tdVal = document.createElement("td");
    tdVal.className = "num";
    tdVal.dataset.label = "Value";
    const valWrap = document.createElement("div");
    valWrap.className = "lab-val-cell";
    const valMain = document.createElement("div");
    valMain.className = "lab-val-main";
    const valSpan = document.createElement("strong");
    const valStr = lb.value_text || (lb.value_num !== null && lb.value_num !== undefined ? String(lb.value_num) : "");
    valSpan.textContent = `${valStr} ${lb.unit || ""}`.trim() || "—";
    valMain.append(valSpan);

    if (hasHistory) {
      const deltaTxt = formatLabDelta(draws[0], draws[1]);
      if (deltaTxt) {
        const dEl = document.createElement("span");
        dEl.className = "lab-delta num";
        dEl.textContent = deltaTxt;
        dEl.title = `Change since ${draws[1].test_date} (${draws[1].value_text || draws[1].value_num})`;
        valMain.append(dEl);
      }
    }
    valWrap.append(valMain);

    if (hasHistory) {
      const chronoPts = [...draws]
        .reverse()
        .filter((d) => d.value_num !== null && d.value_num !== undefined)
        .map((d) => ({ date: d.test_date, value: d.value_num }));
      if (chronoPts.length >= 2) {
        const flagNorm = String(lb.flag || "").trim().toLowerCase();
        const dotColor =
          flagNorm === "abnormal" || flagNorm === "critical"
            ? "var(--danger)"
            : flagNorm && flagNorm !== "normal"
              ? "var(--warm)"
              : "var(--ok)";
        const spark = renderMiniSparkline(chronoPts, {
          refLow: lb.ref_low,
          refHigh: lb.ref_high,
          dotColor,
          ariaLabel: `${lb.biomarker} trend across ${chronoPts.length} draws: ${chronoPts[0].value} to ${chronoPts[chronoPts.length - 1].value}`,
        });
        if (spark) {
          const sparkBtn = document.createElement("button");
          sparkBtn.type = "button";
          sparkBtn.className = "lab-spark-btn";
          sparkBtn.title = isExpanded ? "Hide draw history" : "Click to inspect draw history";
          sparkBtn.setAttribute("aria-expanded", String(isExpanded));
          sparkBtn.append(spark);
          sparkBtn.addEventListener("click", toggleExpand);
          valWrap.append(sparkBtn);
        }
      }
    }
    tdVal.append(valWrap);

    const tdRef = document.createElement("td");
    tdRef.className = "num muted";
    tdRef.dataset.label = "Ref Range";
    const refCell = document.createElement("div");
    refCell.className = "lab-ref-cell";
    const refTxt = document.createElement("span");
    refTxt.textContent = formatRefRange(lb);
    refCell.append(refTxt);
    const rangeBar = buildLabRangeBar(lb);
    if (rangeBar) refCell.append(rangeBar);
    tdRef.append(refCell);

    const tdFlag = document.createElement("td");
    tdFlag.dataset.label = "Flag";
    const pill = document.createElement("span");
    pill.className = `pill ${getLabFlagToneClass(lb.flag)}`;
    pill.textContent = formatLabFlagLabel(lb.flag);
    tdFlag.append(pill);

    const tdAct = document.createElement("td");
    tdAct.className = "lab-actions";
    tdAct.dataset.label = "Actions";
    tdAct.append(makeLabActionWrap(lb, draws));

    tr.append(thBio, tdDate, tdPanel, tdVal, tdRef, tdFlag, tdAct);
    tbody.append(tr);

    if (isExpanded) {
      const hRow = document.createElement("tr");
      hRow.className = "lab-history-row";
      const hCell = document.createElement("td");
      hCell.colSpan = 7;

      const histBox = document.createElement("div");
      histBox.className = "lab-history-list";
      const histTitle = document.createElement("div");
      histTitle.className = "lab-history-heading";
      histTitle.textContent = `Draw history for ${lb.biomarker} (${draws.length} results)`;
      histBox.append(histTitle);

      for (let i = 0; i < draws.length; i += 1) {
        const d = draws[i];
        const prev = draws[i + 1] || null;
        const itemRow = document.createElement("div");
        itemRow.className = "lab-history-item";

        const left = document.createElement("div");
        left.className = "row-inline";
        const dt = document.createElement("span");
        dt.className = "num strong";
        dt.textContent = d.test_date;
        const dv = document.createElement("span");
        dv.className = "num";
        const dValStr = d.value_text || (d.value_num != null ? String(d.value_num) : "—");
        dv.textContent = `${dValStr} ${d.unit || ""}`.trim();
        left.append(dt, dv);

        const dDelta = formatLabDelta(d, prev);
        if (dDelta) {
          const dd = document.createElement("span");
          dd.className = "lab-delta num";
          dd.textContent = dDelta;
          left.append(dd);
        }

        const dp = document.createElement("span");
        dp.className = `pill ${getLabFlagToneClass(d.flag)}`;
        dp.textContent = formatLabFlagLabel(d.flag);
        left.append(dp);

        const dBar = buildLabRangeBar(d);
        if (dBar) left.append(dBar);
        if (d.notes) {
          const dn = document.createElement("span");
          dn.className = "muted";
          dn.style.fontSize = "0.78rem";
          dn.textContent = d.notes;
          left.append(dn);
        }

        itemRow.append(left, makeLabActionWrap(d, draws));
        histBox.append(itemRow);

        if (prev && d.test_date && prev.test_date && prev.test_date < d.test_date) {
          const intervalEvents = computeLabIntervalChanges(
            prev.test_date,
            d.test_date,
            state.meds,
            state.dashboard?.interventions || [],
          );
          const spanDays = diffIsoDays(prev.test_date, d.test_date);
          const chip = document.createElement("div");
          chip.className = "lab-interval-chip";
          const spanBadge = document.createElement("span");
          spanBadge.className = `pill num${intervalEvents.length ? " pill-accent" : ""}`;
          spanBadge.textContent = `${fmtShortMonthDay(prev.test_date)} → ${fmtShortMonthDay(d.test_date)}${spanDays != null ? ` (${spanDays}d)` : ""}`;
          const desc = document.createElement("span");
          desc.className = intervalEvents.length ? "lab-interval-text" : "muted lab-interval-text";
          desc.textContent = intervalEvents.length
            ? intervalEvents.slice(0, 4).join(" · ")
            : "No regimen or habit changes logged during this interval";
          chip.append(spanBadge, desc);
          histBox.append(chip);
        }
      }

      hCell.append(histBox);
      hRow.append(hCell);
      tbody.append(hRow);
    }
  }
  table.append(thead, tbody);
  wrap.append(table);
  labsEl.append(wrap);
}

export function updateProfileUnitLabels(units, { convertInputs = false, prevUnits = null } = {}) {
  const toMetric = units === "metric";
  setText("prof-height-label", toMetric ? "Height (cm)" : "Height (in)");
  setText("prof-target-weight-label", toMetric ? "Target Weight (kg)" : "Target Weight (lb)");
  const hInput = $("prof-height");
  const wInput = $("prof-target-weight");
  if (hInput) {
    hInput.min = toMetric ? "90" : "36";
    hInput.max = toMetric ? "243" : "96";
  }
  if (convertInputs && prevUnits && prevUnits !== units) {
    if (hInput && hInput.value.trim()) {
      const v = Number(hInput.value);
      if (!Number.isNaN(v)) {
        hInput.value = toMetric ? (v * CM_PER_IN).toFixed(1) : (v / CM_PER_IN).toFixed(1);
      }
    }
    if (wInput && wInput.value.trim()) {
      const v = Number(wInput.value);
      if (!Number.isNaN(v)) {
        wInput.value = toMetric ? (v / LB_PER_KG).toFixed(1) : (v * LB_PER_KG).toFixed(1);
      }
    }
  }
  state.profileFormUnits = units;
}

export function setProfileDirty(dirty) {
  state.profileDirty = Boolean(dirty);
  const pill = $("profile-dirty-pill");
  if (pill) pill.hidden = !state.profileDirty;
  if (state.profileDirty) setText("profile-save-status", "");
}

export function computeMedAdherence30d(med, medEvents) {
  const todayStr = localIsoDate();
  const [ty, tm, td] = todayStr.split("-").map(Number);
  const todayDt = new Date(ty, tm - 1, td);
  const cutoffDt = new Date(ty, tm - 1, td - 29);
  const cutoffStr = `${cutoffDt.getFullYear()}-${String(cutoffDt.getMonth() + 1).padStart(2, "0")}-${String(cutoffDt.getDate()).padStart(2, "0")}`;

  const matching = (medEvents || []).filter(
    (ev) =>
      ev.regimen_id === med.id &&
      (ev.status || "taken") === "taken" &&
      String(ev.local_date || "").slice(0, 10) >= cutoffStr,
  );
  const distinctDays = new Set(matching.map((ev) => String(ev.local_date || "").slice(0, 10))).size;

  if (med.schedule_slot === "prn") {
    return {
      text: `30d: ${matching.length} ${matching.length === 1 ? "dose" : "doses"}`,
      cls: "",
    };
  }

  let daysActive = 30;
  if (med.started_on && med.started_on.length >= 10) {
    const [sy, sm, sd] = med.started_on.slice(0, 10).split("-").map(Number);
    const startDt = new Date(sy, sm - 1, sd);
    if (!Number.isNaN(startDt.getTime())) {
      const diff = Math.floor((todayDt.getTime() - startDt.getTime()) / 86400000) + 1;
      daysActive = Math.max(1, Math.min(30, diff));
    }
  }

  if (med.schedule_slot === "weekly") {
    const expectedWeeks = Math.max(1, Math.min(4, Math.ceil(daysActive / 7)));
    const pct = Math.min(100, Math.round((distinctDays / expectedWeeks) * 100));
    const cls = pct >= 75 ? "pill-ok" : pct >= 50 ? "pill-warn" : expectedWeeks >= 2 ? "pill-danger" : "";
    return {
      text: `30d: ${distinctDays}/${expectedWeeks} wk`,
      cls,
    };
  }

  const pct = Math.min(100, Math.round((distinctDays / daysActive) * 100));
  const cls =
    daysActive < 4
      ? pct >= 85
        ? "pill-ok"
        : ""
      : pct >= 85
        ? "pill-ok"
        : pct >= 55
          ? "pill-warn"
          : "pill-danger";
  return {
    text: `30d: ${distinctDays}/${daysActive}d (${pct}%)`,
    cls,
  };
}

function buildPrePostLabBar(labOutcome) {
  if (!labOutcome) return null;
  const preVal = labOutcome.pre_draw?.value_num;
  const postVal = labOutcome.post_draw?.value_num;
  const hasLow = labOutcome.ref_low !== null && labOutcome.ref_low !== undefined && !Number.isNaN(Number(labOutcome.ref_low));
  const hasHigh = labOutcome.ref_high !== null && labOutcome.ref_high !== undefined && !Number.isNaN(Number(labOutcome.ref_high));
  if (preVal == null && postVal == null) return null;
  const nums = [preVal, postVal, hasLow ? Number(labOutcome.ref_low) : null, hasHigh ? Number(labOutcome.ref_high) : null].filter(
    (x) => x !== null && x !== undefined && !Number.isNaN(Number(x)),
  );
  if (!nums.length) return null;
  let minV = Math.min(...nums);
  let maxV = Math.max(...nums);
  const pad = maxV > minV ? (maxV - minV) * 0.2 : 10;
  minV -= pad;
  maxV += pad;
  const span = Math.max(0.001, maxV - minV);
  const pct = (v) => Math.max(4, Math.min(96, ((Number(v) - minV) / span) * 100));

  const track = document.createElement("div");
  track.className = "ledger-lab-track";
  track.setAttribute("role", "img");
  track.setAttribute("aria-label", `${labOutcome.biomarker} pre and post draw position relative to reference range`);

  if (hasLow || hasHigh) {
    const zStart = hasLow ? pct(labOutcome.ref_low) : 0;
    const zEnd = hasHigh ? pct(labOutcome.ref_high) : 100;
    const zone = document.createElement("span");
    zone.className = "ledger-lab-zone";
    zone.style.left = `${zStart.toFixed(1)}%`;
    zone.style.width = `${Math.max(4, zEnd - zStart).toFixed(1)}%`;
    track.append(zone);
  }
  if (preVal != null) {
    const prevDot = document.createElement("span");
    prevDot.className = "ledger-lab-dot-prev";
    prevDot.style.left = `${pct(preVal).toFixed(1)}%`;
    prevDot.title = `Pre-start draw: ${labOutcome.pre_draw.value_text}${labOutcome.unit ? ` ${labOutcome.unit}` : ""} (${labOutcome.pre_draw.test_date})`;
    track.append(prevDot);
  }
  if (postVal != null) {
    const nowDot = document.createElement("span");
    nowDot.className = `ledger-lab-dot-now${labOutcome.improving === false ? " is-warn" : ""}`;
    nowDot.style.left = `${pct(postVal).toFixed(1)}%`;
    nowDot.title = `Latest draw: ${labOutcome.post_draw.value_text}${labOutcome.unit ? ` ${labOutcome.unit}` : ""} (${labOutcome.post_draw.test_date})`;
    track.append(nowDot);
  }
  return track;
}

function verdictMetaForTrial(trial) {
  if (!trial) return null;
  if (trial.lab_outcome) {
    const lo = trial.lab_outcome;
    if (lo.status === "target_reached") return { label: "Target Reached", cls: "pill-ok" };
    if (lo.status === "improving") return { label: "Improving", cls: "pill-ok" };
    if (lo.status === "no_clear_change") return { label: "No clear change", cls: "pill-warn" };
    return { label: "Pending draw", cls: "pill-accent" };
  }
  if (trial.status === "archived") {
    return { label: "No clear change · Stopped", cls: "pill-warn" };
  }
  if (trial.status === "playbook") {
    return { label: "Proven", cls: "pill-ok" };
  }
  if (trial.trial_verdict === "helping") return { label: "Helping", cls: "pill-ok" };
  if (trial.trial_verdict === "no_clear_change") return { label: "No clear change", cls: "pill-warn" };
  return {
    label: `Too early · Day ${trial.days_active || 1}/${trial.planned_days || 14}`,
    cls: "pill-warn",
  };
}

function formatTrialMetricVal(val, unit = "") {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  const u = String(unit || "");
  if (!u) return String(val);
  return u.startsWith("/") ? `${val}${u}` : `${val} ${u}`;
}

export function renderMedsLabsProfile(prof) {
  const medsEl = $("meds-list");
  medsEl.replaceChildren();
  const visibleMeds = state.meds.filter((m) => !pendingDeletes.has(`med:${m.id}`));

  // Map linked trials by regimen_id (prefer testing/playbook over archived)
  const trialsByRegimen = new Map();
  const statusRank = { testing: 0, playbook: 1, idea: 2, paused: 3, archived: 4 };
  for (const iv of state.dashboard?.interventions || []) {
    const rid = String(iv.regimen_id || "").trim();
    if (!rid) continue;
    const prev = trialsByRegimen.get(rid);
    if (!prev || (statusRank[iv.status] ?? 9) < (statusRank[prev.status] ?? 9)) {
      trialsByRegimen.set(rid, iv);
    }
  }

  // Update filter chip counts
  const activeMedsAll = visibleMeds.filter((m) => m.active);
  const counts = {
    all: activeMedsAll.length,
    supplement: activeMedsAll.filter((m) => m.kind === "supplement").length,
    medication: activeMedsAll.filter((m) => m.kind !== "supplement").length,
    trials: activeMedsAll.filter((m) => trialsByRegimen.has(m.id)).length,
    stopped: visibleMeds.filter((m) => !m.active).length,
  };
  const filterLabels = {
    all: "Active",
    supplement: "Supplements",
    medication: "Medications",
    trials: "Linked Trials",
    stopped: "Stopped",
  };
  const filterBar = $("meds-kind-filters");
  if (filterBar) {
    for (const btn of filterBar.querySelectorAll("button[data-med-filter]")) {
      const k = btn.dataset.medFilter || "all";
      btn.setAttribute("aria-pressed", String(state.medsFilter === k));
      const span = btn.querySelector("span") || btn;
      span.textContent = `${filterLabels[k] || k} (${counts[k] ?? 0})`;
    }
  }

  const filteredMeds = visibleMeds.filter((m) => {
    if (state.medsFilter === "stopped") return !m.active;
    if (!m.active) return false;
    if (state.medsFilter === "supplement") return m.kind === "supplement";
    if (state.medsFilter === "medication") return m.kind !== "supplement";
    if (state.medsFilter === "trials") return trialsByRegimen.has(m.id);
    return true;
  });

  if (!filteredMeds.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = visibleMeds.length
      ? "No medications or supplements match this filter."
      : "No medications or supplements recorded.";
    medsEl.append(p);
  }

  // Unique existing lab biomarkers for Track as Trial selector
  const labBiomarkers = [...new Set(state.labs.map((lb) => String(lb.biomarker || "").trim()).filter(Boolean))].sort(
    (a, b) => a.localeCompare(b),
  );

  for (const m of filteredMeds) {
    const linkedTrial = trialsByRegimen.get(m.id) || null;
    const isFormDose = state.medInlineForm.id === m.id && state.medInlineForm.kind === "dose";
    const isFormTrial = state.medInlineForm.id === m.id && state.medInlineForm.kind === "trial";

    const card = document.createElement("article");
    card.className = `med-row ledger-item${linkedTrial && m.active ? " is-trial" : ""}${!m.active ? " is-stopped" : ""}`;

    const top = document.createElement("div");
    top.className = "row-between";

    const left = document.createElement("div");
    left.className = "row-inline";
    const name = document.createElement("strong");
    name.className = "ledger-med-name";
    name.textContent = m.name;
    left.append(name);

    if (m.dose) {
      const doseTag = document.createElement("span");
      doseTag.className = "med-dose-tag num";
      doseTag.textContent = m.dose;
      left.append(doseTag);
    }

    const kindLabel = m.kind === "supplement" ? "Supplement" : "Medication";
    const schedLabel = formatMedScheduleLabel(m.schedule_slot, m.schedule_day);
    const slotBadge = document.createElement("span");
    slotBadge.className = "pill";
    slotBadge.textContent = `${kindLabel} · ${schedLabel}`;
    left.append(slotBadge);

    if (m.active) {
      const adh = computeMedAdherence30d(m, state.medEvents);
      const adhPill = document.createElement("span");
      adhPill.className = `pill med-adherence-badge num${adh.cls ? ` ${adh.cls}` : ""}`;
      adhPill.textContent = adh.text;
      left.append(adhPill);
    } else {
      const stoppedPill = document.createElement("span");
      stoppedPill.className = "pill";
      stoppedPill.textContent = m.ended_on ? `Stopped ${m.ended_on}` : "Stopped";
      left.append(stoppedPill);
    }

    const vMeta = verdictMetaForTrial(linkedTrial);
    if (vMeta) {
      const vPill = document.createElement("span");
      vPill.className = `pill ${vMeta.cls}`;
      const vDot = document.createElement("span");
      vDot.className = "badge-dot";
      vDot.setAttribute("aria-hidden", "true");
      const vLbl = document.createElement("span");
      vLbl.textContent = vMeta.label;
      vPill.append(vDot, vLbl);
      left.append(vPill);
    }

    const actions = document.createElement("div");
    actions.className = "row-inline";
    if (m.active) {
      const doseBtn = document.createElement("button");
      doseBtn.type = "button";
      doseBtn.className = "btn btn-sm";
      doseBtn.textContent = isFormDose ? "Close" : "Log Dose Change";
      doseBtn.addEventListener("click", () => {
        state.medInlineForm = isFormDose ? { id: null, kind: null } : { id: m.id, kind: "dose" };
        renderMedsLabsProfile(currentProfile());
      });
      actions.append(doseBtn);

      if (!linkedTrial || linkedTrial.status === "archived") {
        const trialBtn = document.createElement("button");
        trialBtn.type = "button";
        trialBtn.className = "btn btn-ghost btn-sm";
        trialBtn.textContent = isFormTrial ? "Cancel" : "Track as Trial";
        trialBtn.addEventListener("click", () => {
          state.medInlineForm = isFormTrial ? { id: null, kind: null } : { id: m.id, kind: "trial" };
          renderMedsLabsProfile(currentProfile());
        });
        actions.append(trialBtn);
      }
    }

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditMedDialog(m));

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "btn btn-ghost btn-sm";
    toggleBtn.textContent = m.active ? "Stop" : "Reactivate";
    toggleBtn.addEventListener("click", async () => {
      try {
        await apiJson(`/api/meds/${m.id}`, {
          method: "PATCH",
          body: JSON.stringify({ active: !m.active, ended_on: m.active ? localIsoDate() : "" }),
        });
        showToast(m.active ? `Stopped ${m.name}` : `Reactivated ${m.name}`, { tone: "info" });
        await loadAllData();
      } catch (err) {
        showToast(`Could not update medication: ${err.message}`, { tone: "danger" });
      }
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-ghost btn-sm text-danger";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", () => {
      const snapshot = m;
      scheduleUndoableDelete({
        key: `med:${m.id}`,
        label: `"${m.name}"`,
        deleteUrl: `/api/meds/${m.id}`,
        removeLocal: () => {
          state.meds = state.meds.filter((x) => x.id !== m.id);
          renderMedsLabsProfile(currentProfile());
        },
        restoreLocal: () => {
          if (!state.meds.some((x) => x.id === snapshot.id)) {
            state.meds = [snapshot, ...state.meds];
          }
          renderMedsLabsProfile(currentProfile());
        },
        onCommitted: () => loadAllData(),
      });
    });
    actions.append(editBtn, toggleBtn, delBtn);
    top.append(left, actions);
    card.append(top);

    // Intended effect & dosing notes
    if ((m.intended_effect || "").trim()) {
      const intentEl = document.createElement("div");
      intentEl.className = "intent-strip";
      const lbl = document.createElement("span");
      lbl.className = "intent-label";
      lbl.textContent = "Intended effect";
      const txt = document.createElement("span");
      txt.textContent = m.intended_effect.trim();
      intentEl.append(lbl, txt);
      card.append(intentEl);
    }
    if ((m.notes || "").trim()) {
      const notesEl = document.createElement("div");
      notesEl.className = "muted tiny ledger-notes-line";
      notesEl.textContent = m.notes.trim();
      card.append(notesEl);
    }

    // Append-only Dose History strip
    const steps =
      Array.isArray(m.dose_history) && m.dose_history.length
        ? m.dose_history
        : m.started_on
          ? [{ effective_on: m.started_on, dose: m.dose || "Active", change_reason: m.change_note || "" }]
          : [];
    if (steps.length) {
      const hist = document.createElement("div");
      hist.className = "dose-history num";
      steps.forEach((step, idx) => {
        if (idx > 0) {
          const arr = document.createElement("span");
          arr.className = "dose-arrow";
          arr.setAttribute("aria-hidden", "true");
          arr.append(tbIcon("arrow-right", "sm"));
          hist.append(arr);
        }
        const stEl = document.createElement("span");
        stEl.className = `dose-step${idx === steps.length - 1 ? " is-current" : ""}`;
        stEl.textContent = `${fmtShortMonthDay(step.effective_on)}: ${step.dose || "Started"}`;
        hist.append(stEl);
      });
      if (!m.active && m.ended_on) {
        const arr = document.createElement("span");
        arr.className = "dose-arrow";
        arr.setAttribute("aria-hidden", "true");
        arr.append(tbIcon("arrow-right", "sm"));
        const stopStep = document.createElement("span");
        stopStep.className = "dose-step";
        stopStep.textContent = `${fmtShortMonthDay(m.ended_on)}: Stopped`;
        hist.append(arr, stopStep);
      }
      const latestNote = (steps[steps.length - 1]?.change_reason || m.change_note || "").trim();
      if (latestNote) {
        const nl = document.createElement("div");
        nl.className = "dose-note-line";
        nl.textContent = `Change note: ${latestNote}`;
        hist.append(nl);
      }
      card.append(hist);
    }

    // Inline Log Dose Change drawer
    if (isFormDose) {
      const form = document.createElement("form");
      form.className = "inline-drawer-form";
      form.setAttribute("autocomplete", "off");

      const makeField = (labelText, id, inputEl) => {
        const wrap = document.createElement("div");
        wrap.className = "field";
        const lbl = document.createElement("label");
        lbl.htmlFor = id;
        lbl.textContent = labelText;
        inputEl.id = id;
        wrap.append(lbl, inputEl);
        return wrap;
      };

      const doseIn = document.createElement("input");
      doseIn.type = "text";
      doseIn.name = "dose";
      doseIn.required = true;
      doseIn.placeholder = "e.g. 400 mg";
      doseIn.value = m.dose || "";
      disableAutofill(doseIn);

      const dateIn = document.createElement("input");
      dateIn.type = "date";
      dateIn.name = "effective_on";
      dateIn.required = true;
      dateIn.value = localIsoDate();
      disableAutofill(dateIn);

      const noteIn = document.createElement("input");
      noteIn.type = "text";
      noteIn.name = "change_reason";
      noteIn.placeholder = "Reason for dose step";
      disableAutofill(noteIn);

      const foot = document.createElement("div");
      foot.className = "form-actions";
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-ghost btn-sm";
      cancelBtn.textContent = "Cancel";
      cancelBtn.addEventListener("click", () => {
        state.medInlineForm = { id: null, kind: null };
        renderMedsLabsProfile(currentProfile());
      });
      const saveBtn = document.createElement("button");
      saveBtn.type = "submit";
      saveBtn.className = "btn btn-primary btn-sm";
      saveBtn.textContent = "Record Titration Step";
      foot.append(cancelBtn, saveBtn);

      form.append(
        makeField("New Dose", `nd-${m.id}`, doseIn),
        makeField("Effective Date", `dt-${m.id}`, dateIn),
        makeField("Change Note", `nt-${m.id}`, noteIn),
        foot,
      );
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const nextDose = doseIn.value.trim();
        if (!nextDose) return;
        saveBtn.disabled = true;
        try {
          await apiJson(`/api/meds/${m.id}/dose-change`, {
            method: "POST",
            body: JSON.stringify({
              dose: nextDose,
              effective_on: dateIn.value.trim() || localIsoDate(),
              change_reason: noteIn.value.trim(),
            }),
          });
          state.medInlineForm = { id: null, kind: null };
          showToast(`Logged dose change for ${m.name} (${nextDose})`, { tone: "ok" });
          await loadAllData();
        } catch (err) {
          saveBtn.disabled = false;
          showToast(`Could not record dose change: ${err.message}`, { tone: "danger" });
        }
      });
      card.append(form);
    }

    // Inline Track as Trial drawer
    if (isFormTrial) {
      const form = document.createElement("form");
      form.className = "inline-drawer-form";
      form.setAttribute("autocomplete", "off");

      const makeField = (labelText, id, inputEl) => {
        const wrap = document.createElement("div");
        wrap.className = "field";
        const lbl = document.createElement("label");
        lbl.htmlFor = id;
        lbl.textContent = labelText;
        inputEl.id = id;
        wrap.append(lbl, inputEl);
        return wrap;
      };

      const targetSel = document.createElement("select");
      targetSel.name = "target";
      targetSel.setAttribute("autocomplete", "off");
      targetSel.setAttribute("data-1p-ignore", "true");
      const dailyGroup = document.createElement("optgroup");
      dailyGroup.label = "Daily Vitals & Recovery";
      for (const [k, label] of Object.entries(METRIC_LABELS)) {
        if (k === "glucose_mg_dl") continue;
        const opt = document.createElement("option");
        opt.value = `metric:${k}`;
        opt.textContent = `${label} (${LOWER_IS_BETTER_METRICS.has(k) ? "lower" : "higher"})`;
        dailyGroup.append(opt);
      }
      targetSel.append(dailyGroup);
      if (labBiomarkers.length) {
        const labGroup = document.createElement("optgroup");
        labGroup.label = "Lab Biomarkers";
        for (const bio of labBiomarkers) {
          const opt = document.createElement("option");
          opt.value = `lab:${bio}`;
          opt.textContent = `Lab: ${bio}`;
          labGroup.append(opt);
        }
        targetSel.append(labGroup);
      }

      const daysSel = document.createElement("select");
      daysSel.name = "duration_days";
      daysSel.setAttribute("autocomplete", "off");
      daysSel.setAttribute("data-1p-ignore", "true");
      for (const dOpt of [14, 21, 30, 90]) {
        const opt = document.createElement("option");
        opt.value = String(dOpt);
        opt.textContent = `${dOpt} days`;
        daysSel.append(opt);
      }

      const intentIn = document.createElement("input");
      intentIn.type = "text";
      intentIn.name = "intended_effect";
      intentIn.placeholder = "What should improve?";
      intentIn.value = m.intended_effect || "";
      disableAutofill(intentIn);

      const foot = document.createElement("div");
      foot.className = "form-actions";
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-ghost btn-sm";
      cancelBtn.textContent = "Cancel";
      cancelBtn.addEventListener("click", () => {
        state.medInlineForm = { id: null, kind: null };
        renderMedsLabsProfile(currentProfile());
      });
      const startBtn = document.createElement("button");
      startBtn.type = "submit";
      startBtn.className = "btn btn-primary btn-sm";
      startBtn.textContent = "Link & Start Trial";
      foot.append(cancelBtn, startBtn);

      form.append(
        makeField("Target Outcome", `tm-${m.id}`, targetSel),
        makeField("Trial Window", `td-${m.id}`, daysSel),
        makeField("Intended Effect", `th-${m.id}`, intentIn),
        foot,
      );
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        startBtn.disabled = true;
        const rawTarget = targetSel.value;
        const isLab = rawTarget.startsWith("lab:");
        const metricKey = isLab ? "sleep_hours" : rawTarget.replace(/^metric:/, "");
        const bioName = isLab ? rawTarget.replace(/^lab:/, "") : "";
        const durationDays = Number(daysSel.value) || 14;
        const intentTxt = intentIn.value.trim();
        const isLowerBio = /\b(ldl|a1c|hba1c|glucose|triglyceride|apob|crp|hs-crp|cortisol|insulin)\b/i.test(bioName);
        const dir = isLab ? (isLowerBio ? "lower" : "higher") : LOWER_IS_BETTER_METRICS.has(metricKey) ? "lower" : "higher";
        const startDt = m.started_on || localIsoDate();
        const lag = isLab
          ? 0
          : inferOutcomeLagDaysClient({
              target_metric: metricKey,
              title: `${m.name} ${m.schedule_slot}`,
              rule_text: `Take ${m.name} ${m.dose} (${m.schedule_slot})`,
              hypothesis: intentTxt,
            });
        try {
          if (intentTxt && intentTxt !== (m.intended_effect || "").trim()) {
            await apiJson(`/api/meds/${m.id}`, {
              method: "PATCH",
              body: JSON.stringify({ intended_effect: intentTxt }),
            });
          }
          await apiJson("/api/interventions", {
            method: "POST",
            body: JSON.stringify({
              title: `${m.name} ${m.dose || ""}`.trim(),
              rule_text: `Take ${m.name}${m.dose ? ` ${m.dose}` : ""} (${schedLabel})`,
              hypothesis: intentTxt || `Track effect of ${m.name} on ${isLab ? bioName : METRIC_LABELS[metricKey] || metricKey}`,
              status: "testing",
              target_metric: metricKey,
              target_direction: dir,
              outcome_lag_days: lag,
              start_date: startDt,
              planned_end_date: addIsoDays(startDt, durationDays),
              duration_days: durationDays,
              regimen_id: m.id,
              target_biomarker: bioName,
            }),
          });
          state.medInlineForm = { id: null, kind: null };
          showToast(`Linked "${m.name}" to trial`, { tone: "ok" });
          await loadAllData();
        } catch (err) {
          startBtn.disabled = false;
          showToast(`Could not link trial: ${err.message}`, { tone: "danger" });
        }
      });
      card.append(form);
    }

    // 3-Cell Effect Readout Well for linked trials
    if (linkedTrial) {
      const grid = document.createElement("div");
      grid.className = "effect-grid";
      const lo = linkedTrial.lab_outcome;

      if (lo) {
        const c1 = document.createElement("div");
        c1.className = "effect-cell";
        const k1 = document.createElement("span");
        k1.className = "effect-k";
        k1.textContent = `Pre → Post · ${lo.biomarker}`;
        const v1 = document.createElement("span");
        v1.className = "effect-v num";
        const preTxt = lo.pre_draw
          ? `${lo.pre_draw.value_text}${lo.unit ? ` ${lo.unit}` : ""} (${fmtShortMonthDay(lo.pre_draw.test_date)})`
          : "No pre-start draw";
        const postTxt = lo.post_draw
          ? `${lo.post_draw.value_text}${lo.unit ? ` ${lo.unit}` : ""} (${fmtShortMonthDay(lo.post_draw.test_date)})`
          : "Awaiting follow-up";
        v1.textContent = `${preTxt} → ${postTxt}`;
        const s1 = document.createElement("span");
        s1.className = "effect-sub";
        s1.textContent = `Linked to Lab Results · ${lo.biomarker}`;
        c1.append(k1, v1, s1);

        const c2 = document.createElement("div");
        c2.className = "effect-cell";
        const k2 = document.createElement("span");
        k2.className = "effect-k";
        k2.textContent = "Observed Effect";
        const v2 = document.createElement("span");
        if (lo.delta !== null && lo.delta !== undefined) {
          v2.className = `tb-delta num ${lo.improving === true ? "tb-delta-pos" : lo.improving === false ? "tb-delta-neg" : "tb-delta-flat"}`;
          v2.textContent = `${lo.delta > 0 ? "+" : ""}${lo.delta}${lo.unit ? ` ${lo.unit}` : ""}`;
        } else {
          v2.className = "effect-v";
          v2.textContent = "Pending draw";
        }
        const s2 = document.createElement("span");
        s2.className = "effect-sub";
        s2.textContent = "Latest pre-start vs. post-start draw";
        c2.append(k2, v2, s2);

        const c3 = document.createElement("div");
        c3.className = "effect-cell";
        const k3 = document.createElement("span");
        k3.className = "effect-k";
        k3.textContent = "Reference Range";
        const v3 = document.createElement("span");
        v3.className = "effect-v num";
        const hasLow = lo.ref_low !== null && lo.ref_low !== undefined;
        const hasHigh = lo.ref_high !== null && lo.ref_high !== undefined;
        v3.textContent =
          hasLow && hasHigh
            ? `${lo.ref_low}–${lo.ref_high}${lo.unit ? ` ${lo.unit}` : ""}`
            : hasHigh
              ? `<${lo.ref_high}${lo.unit ? ` ${lo.unit}` : ""}`
              : hasLow
                ? `>${lo.ref_low}${lo.unit ? ` ${lo.unit}` : ""}`
                : "Not specified";
        c3.append(k3, v3);
        const bar = buildPrePostLabBar(lo);
        if (bar) c3.append(bar);
        grid.append(c1, c2, c3);
      } else {
        const lagTxt = Number(linkedTrial.outcome_lag_days || 0) >= 1 ? ` (+${linkedTrial.outcome_lag_days}d lag)` : "";
        const c1 = document.createElement("div");
        c1.className = "effect-cell";
        const k1 = document.createElement("span");
        k1.className = "effect-k";
        k1.textContent = `${linkedTrial.metric_label}${lagTxt}`;
        const v1 = document.createElement("span");
        v1.className = "effect-v num";
        const bTxt =
          linkedTrial.baseline_avg != null
            ? `${formatTrialMetricVal(linkedTrial.baseline_avg, linkedTrial.metric_unit)} (n=${linkedTrial.baseline_n})`
            : "Gathering baseline";
        const dTxt =
          linkedTrial.during_avg != null
            ? `${formatTrialMetricVal(linkedTrial.during_avg, linkedTrial.metric_unit)} (n=${linkedTrial.during_n})`
            : "Gathering data";
        v1.textContent = `${bTxt} → ${dTxt}`;
        const s1 = document.createElement("span");
        s1.className = "effect-sub";
        s1.textContent = `Auto-detected from Today's ${schedLabel} med log`;
        c1.append(k1, v1, s1);

        const c2 = document.createElement("div");
        c2.className = "effect-cell";
        const k2 = document.createElement("span");
        k2.className = "effect-k";
        k2.textContent = "Observed Effect";
        const effDelta = linkedTrial.adherent_delta ?? linkedTrial.delta;
        const v2 = document.createElement("span");
        if (effDelta !== null && effDelta !== undefined) {
          const isPos = linkedTrial.improving === true;
          const isNeg = linkedTrial.improving === false;
          v2.className = `tb-delta num ${isPos ? "tb-delta-pos" : isNeg ? "tb-delta-neg" : "tb-delta-flat"}`;
          v2.textContent = `${effDelta > 0 ? "+" : ""}${formatTrialMetricVal(effDelta, linkedTrial.metric_unit)}`;
        } else {
          v2.className = "effect-v";
          v2.textContent = `Day ${linkedTrial.days_active || 1}/${linkedTrial.planned_days || 14}`;
        }
        const s2 = document.createElement("span");
        s2.className = "effect-sub";
        s2.textContent =
          linkedTrial.during_n < 5 ? "Need n≥5 trial days for verdict" : "Pre-start baseline vs. active phase";
        c2.append(k2, v2, s2);

        const c3 = document.createElement("div");
        c3.className = "effect-cell";
        const k3 = document.createElement("span");
        k3.className = "effect-k";
        k3.textContent = linkedTrial.untaken_avg != null ? "Taken vs. untaken" : "7d Auto-Linked Adherence";
        const v3 = document.createElement("span");
        v3.className = "effect-v num";
        if (linkedTrial.adherent_avg != null && linkedTrial.untaken_avg != null) {
          v3.textContent = `${formatTrialMetricVal(linkedTrial.adherent_avg, linkedTrial.metric_unit)} vs ${formatTrialMetricVal(linkedTrial.untaken_avg, linkedTrial.metric_unit)}`;
        } else {
          v3.textContent = `${linkedTrial.adherence_7d_done}/${linkedTrial.adherence_7d_total} days`;
        }
        const s3 = document.createElement("span");
        s3.className = "effect-sub num";
        s3.textContent =
          linkedTrial.adherent_n && linkedTrial.untaken_n
            ? `n=${linkedTrial.adherent_n} taken · n=${linkedTrial.untaken_n} missed`
            : "Synced automatically from Today";
        c3.append(k3, v3, s3);

        if (Array.isArray(linkedTrial.recent_dots) && linkedTrial.recent_dots.length) {
          const dotsRow = document.createElement("div");
          dotsRow.className = "ledger-dots-row";
          dotsRow.title = "Last 7 days auto-filled from med log";
          for (const dot of linkedTrial.recent_dots) {
            const sq = document.createElement("span");
            sq.className = `ledger-dot-sq is-${dot.status || "none"}`;
            sq.title = `${dot.date}: ${dot.status || "not logged"}`;
            dotsRow.append(sq);
          }
          c3.append(dotsRow);
        }
        grid.append(c1, c2, c3);
      }
      card.append(grid);
    }

    medsEl.append(card);
  }

  renderLabsTable();

  // Dirty-guard Profile fields so background refreshes never clobber unsaved user edits
  if (state.profileDirty) return;

  const units = state.suitePrefs?.units || prof.units || "us";
  $("prof-age").value = prof.age ?? "";
  $("prof-sex").value = prof.sex ?? "";
  updateProfileUnitLabels(units);
  $("prof-height").value =
    prof.height_in != null
      ? units === "metric"
        ? (Number(prof.height_in) * CM_PER_IN).toFixed(1)
        : prof.height_in
      : "";
  $("prof-target-weight").value =
    prof.target_weight_lb != null
      ? units === "metric"
        ? (Number(prof.target_weight_lb) / LB_PER_KG).toFixed(1)
        : prof.target_weight_lb
      : "";
  $("prof-target-sleep").value = prof.target_sleep_hours ?? 7.5;
  $("prof-target-bp").value = prof.target_bp_sys ?? 120;
  $("prof-target-bp-dia").value = prof.target_bp_dia ?? 80;
  $("prof-goals").value = prof.goals_text || "";
  $("prof-doc-q").value = (prof.doctor_questions || []).join("\n");
}

function fmtShortIsoDate(iso) {
  const s = String(iso || "").slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
  const [y, m, d] = s.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

export function renderDoctorSummary(doc) {
  const host = $("doctor-summary-body");
  if (!host) return;
  host.replaceChildren();
  if (!doc) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Expand to generate your clinician brief.";
    host.append(p);
    return;
  }

  const prof = doc.profile || currentProfile();
  const labsSel = $("doctor-labs-select");
  if (labsSel) {
    const abnCnt = Number(doc.labs_abnormal_count || 0);
    const totCnt = Number(doc.labs_total_count || 0);
    const abnOpt = labsSel.querySelector('option[value="abnormal"]');
    const allOpt = labsSel.querySelector('option[value="all"]');
    if (abnOpt) abnOpt.textContent = abnCnt ? `Flagged only (${abnCnt})` : "Flagged only";
    if (allOpt) allOpt.textContent = totCnt ? `All labs (${totCnt})` : "All labs";
  }

  // 1. Header strip (window + profile metadata)
  const head = document.createElement("div");
  head.className = "doctor-brief-head tb-print-header";
  const hTitle = document.createElement("div");
  hTitle.className = "doctor-brief-title";
  const hStrong = document.createElement("strong");
  hStrong.textContent = `Health Summary · Last ${doc.days} Days`;
  const rangeSpan = document.createElement("span");
  rangeSpan.className = "muted num tiny";
  rangeSpan.textContent = `${fmtShortIsoDate(doc.window_start)} – ${fmtShortIsoDate(doc.window_end)}`;
  hTitle.append(hStrong, rangeSpan);
  head.append(hTitle);

  const metaBits = [];
  if (prof.age) metaBits.push(`Age ${prof.age}`);
  if (prof.sex) metaBits.push(String(prof.sex));
  if (prof.height_in) {
    const h = Number(prof.height_in);
    metaBits.push(
      prof.units === "metric"
        ? `${Math.round(h * CM_PER_IN)} cm`
        : `${Math.floor(h / 12)}'${Math.round(h % 12)}"`,
    );
  }
  if (metaBits.length || prof.goals_text) {
    const metaEl = document.createElement("div");
    metaEl.className = "doctor-brief-meta muted";
    metaEl.textContent = [metaBits.join(" · "), prof.goals_text ? `Goals: ${prof.goals_text}` : ""]
      .filter(Boolean)
      .join(" — ");
    head.append(metaEl);
  }
  host.append(head);

  // 2. 4-Card Clinical Snapshot Grid (BP, Weight, Sleep, Activity & Diet)
  const bp = doc.blood_pressure || {};
  const bpOv = bp.overall;
  const w = doc.weight || {};
  const sl = doc.sleep || {};
  const act = doc.activity || {};
  const nut = doc.nutrition || {};

  const kpiGrid = document.createElement("div");
  kpiGrid.className = "doctor-kpi-grid";

  const makeKpi = ({ label, value, badge, lines }) => {
    const card = document.createElement("div");
    card.className = "doctor-kpi-card tb-print-keep";
    const lbl = document.createElement("div");
    lbl.className = "kpi-label";
    lbl.textContent = label;
    const valRow = document.createElement("div");
    valRow.className = "kpi-value-row";
    const valEl = document.createElement("div");
    valEl.className = "doctor-kpi-val num";
    valEl.textContent = value;
    valRow.append(valEl);
    if (badge) {
      const b = document.createElement("span");
      b.className = `pill kpi-stage-pill ${badge.cls}`;
      b.textContent = badge.text;
      valRow.append(b);
    }
    card.append(lbl, valRow);
    for (const line of lines.filter(Boolean)) {
      const sub = document.createElement("div");
      sub.className = `doctor-kpi-sub num${line.tone ? ` text-${line.tone}` : ""}`;
      sub.textContent = typeof line === "string" ? line : line.text;
      card.append(sub);
    }
    return card;
  };

  // BP card
  const bpLines = [];
  if (bpOv) {
    const amPm = [];
    if (bp.am) amPm.push(`AM ${bp.am.avg_sys}/${bp.am.avg_dia} (n=${bp.am.count})`);
    if (bp.pm) amPm.push(`PM ${bp.pm.avg_sys}/${bp.pm.avg_dia} (n=${bp.pm.count})`);
    if (amPm.length) bpLines.push(amPm.join(" · "));
    const extra = [`n=${bpOv.count}`, `${bp.pct_ge_130_80 ?? 0}% ≥130/80`];
    if (bp.avg_pulse) extra.push(`Pulse ${bp.avg_pulse}`);
    bpLines.push(extra.join(" · "));
    if (bp.urgent_ge_180_120_count > 0) {
      bpLines.push({ text: `${bp.urgent_ge_180_120_count} urgent reading(s) ≥180/120`, tone: "danger" });
    }
  } else {
    bpLines.push("No BP readings in window");
  }
  const bpToneCls = bp.aha_tone === "danger" ? "pill-danger" : bp.aha_tone === "warn" ? "pill-warn" : "pill-ok";
  kpiGrid.append(
    makeKpi({
      label: "Blood Pressure",
      value: bpOv ? `${bpOv.avg_sys}/${bpOv.avg_dia}` : "—",
      badge: bp.aha_stage ? { text: bp.aha_stage, cls: bpToneCls } : null,
      lines: bpLines,
    }),
  );

  // Weight card
  const wLines = [];
  if (w.count > 0) {
    if (w.change_lb != null) {
      wLines.push(`${formatWeightDelta(w.change_lb, prof)} from ${formatWeight(w.start_lb, prof)}`);
    }
    const rangeTxt =
      w.min_lb != null && w.max_lb != null && w.min_lb !== w.max_lb
        ? `Range ${formatWeight(w.min_lb, prof)}–${formatWeight(w.max_lb, prof)} · n=${w.count}`
        : `${w.count} weigh-in${w.count === 1 ? "" : "s"}`;
    wLines.push(rangeTxt);
  } else {
    wLines.push("No weigh-ins in window");
  }
  kpiGrid.append(
    makeKpi({
      label: "Weight",
      value: w.latest_lb != null ? formatWeight(w.latest_lb, prof) : "—",
      badge: null,
      lines: wLines,
    }),
  );

  // Sleep card
  const slLines = [];
  if (sl.count > 0) {
    slLines.push(`${sl.count} nights · ${sl.nights_under_6h} under 6h`);
    const recBits = [];
    if (sl.avg_rhr) recBits.push(`RHR ${sl.avg_rhr} bpm`);
    if (sl.avg_hrv_ms) recBits.push(`HRV ${sl.avg_hrv_ms} ms`);
    if (recBits.length) slLines.push(recBits.join(" · "));
  } else {
    slLines.push("No sleep logs in window");
  }
  kpiGrid.append(
    makeKpi({
      label: "Sleep",
      value: sl.avg_hours != null ? `${sl.avg_hours} hrs` : "—",
      badge: null,
      lines: slLines,
    }),
  );

  // Activity & Guardrails card
  const actLines = [];
  if (nut.avg_sodium_mg != null) {
    actLines.push(`Sodium ~${Number(nut.avg_sodium_mg).toLocaleString()} mg/d`);
  }
  if (nut.avg_weekly_drinks != null) {
    actLines.push(`Alcohol ~${nut.avg_weekly_drinks} drinks/wk`);
  }
  if (!actLines.length) {
    actLines.push(act.avg_daily_min != null ? `~${act.avg_daily_min} min/logged day` : "No activity logged");
  }
  kpiGrid.append(
    makeKpi({
      label: "Activity & Diet",
      value: act.avg_weekly_min != null ? `${Math.round(act.avg_weekly_min)} min/wk` : "—",
      badge: null,
      lines: actLines,
    }),
  );
  host.append(kpiGrid);

  // Helper for clean section blocks
  const makeSection = (titleText) => {
    const sec = document.createElement("section");
    sec.className = "doctor-section tb-print-keep";
    const h = document.createElement("h4");
    h.className = "doctor-section-title";
    h.textContent = titleText;
    sec.append(h);
    return sec;
  };

  // 3. Visit Questions (front and center for clinician visits!)
  const questions = doc.doctor_questions || [];
  const qSec = makeSection("Questions for This Visit");
  if (questions.length) {
    const ul = document.createElement("ul");
    ul.className = "doctor-questions-list";
    for (const q of questions) {
      const li = document.createElement("li");
      li.textContent = q;
      ul.append(li);
    }
    qSec.append(ul);
  } else {
    const emptyQ = document.createElement("p");
    emptyQ.className = "muted tiny";
    emptyQ.textContent = "None queued yet — add questions in Profile or via the AI Advisor.";
    qSec.append(emptyQ);
  }
  host.append(qSec);

  // 4. Active Medications & Supplements Table
  const meds = doc.active_medications || [];
  const medSec = makeSection("Active Medications & Supplements");
  if (meds.length) {
    const wrap = document.createElement("div");
    wrap.className = "table-wrapper";
    const tbl = document.createElement("table");
    tbl.className = "doctor-table";
    const thead = document.createElement("thead");
    const trH = document.createElement("tr");
    for (const col of ["Medication", "Dose", "Schedule", "30d Logged"]) {
      const th = document.createElement("th");
      th.scope = "col";
      th.textContent = col;
      trH.append(th);
    }
    thead.append(trH);
    const tbody = document.createElement("tbody");
    for (const m of meds) {
      const tr = document.createElement("tr");
      const tdName = document.createElement("td");
      const strong = document.createElement("strong");
      strong.textContent = m.name;
      tdName.append(strong);
      if (m.started_on || m.intended_effect) {
        const st = document.createElement("div");
        st.className = "muted tiny";
        st.textContent = [m.started_on ? `Since ${m.started_on}` : "", m.intended_effect || ""]
          .filter(Boolean)
          .join(" · ");
        tdName.append(st);
      }
      const tdDose = document.createElement("td");
      tdDose.textContent = m.dose || "—";
      const tdSched = document.createElement("td");
      tdSched.textContent = formatMedScheduleLabel(m.schedule_slot, m.schedule_day);
      const tdAdh = document.createElement("td");
      tdAdh.className = "num";
      tdAdh.textContent =
        m.schedule_slot === "prn"
          ? "As needed"
          : m.schedule_slot === "weekly"
            ? `${m.adherence_30d_days} dose${m.adherence_30d_days === 1 ? "" : "s"}`
            : `${m.adherence_30d_days}/30d`;
      tr.append(tdName, tdDose, tdSched, tdAdh);
      tbody.append(tr);
    }
    tbl.append(thead, tbody);
    wrap.append(tbl);
    medSec.append(wrap);
  } else {
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "No active medications or supplements recorded.";
    medSec.append(p);
  }
  host.append(medSec);

  // 4b. Recent Regimen & Trial Changes (within selected window)
  const changes = doc.recent_changes || [];
  if (changes.length) {
    const chgSec = makeSection("Recent Regimen & Trial Changes");
    const ul = document.createElement("ul");
    ul.className = "doctor-changes-list num";
    for (const ch of changes.slice(0, 12)) {
      const li = document.createElement("li");
      li.className = "doctor-change-row";
      const dtSpan = document.createElement("span");
      dtSpan.className = "doctor-change-date";
      dtSpan.textContent = ch.date || "";
      const txtWrap = document.createElement("span");
      const titleStrong = document.createElement("strong");
      titleStrong.textContent = ch.title || "";
      txtWrap.append(titleStrong, document.createTextNode(ch.detail ? ` — ${ch.detail}` : ""));
      li.append(dtSpan, txtWrap);
      ul.append(li);
    }
    chgSec.append(ul);
    host.append(chgSec);
  }

  // 5. Symptoms (only if logged in window)
  const syms = doc.symptoms || [];
  if (syms.length) {
    const symSec = makeSection("Logged Symptoms");
    const list = document.createElement("div");
    list.className = "doctor-pill-list";
    for (const s of syms) {
      const pill = document.createElement("span");
      pill.className = "pill";
      pill.textContent = `${s.symptom} (${s.count}×)`;
      list.append(pill);
    }
    symSec.append(list);
    host.append(symSec);
  }

  // 6. Active Lifestyle Habits & Experiments (only if any)
  const habits = doc.playbook_interventions || [];
  const exps = doc.active_experiments || [];
  if (habits.length || exps.length) {
    const habSec = makeSection("Lifestyle Habits & Trials");
    const ul = document.createElement("ul");
    ul.className = "doctor-list";
    for (const h of habits) {
      const li = document.createElement("li");
      const strong = document.createElement("strong");
      strong.textContent = h.title;
      li.append(
        strong,
        document.createTextNode(
          `${h.effect ? ` — ${h.effect}` : ""} (30d: ${h.adherence_30d})`,
        ),
      );
      ul.append(li);
    }
    for (const e of exps) {
      const li = document.createElement("li");
      const strong = document.createElement("strong");
      strong.textContent = e.title;
      const deltaTxt =
        e.delta != null ? ` · ${e.delta > 0 ? "+" : ""}${e.delta} ${e.unit || ""} ${e.metric_label || ""}`.trimEnd() : "";
      li.append(strong, document.createTextNode(` (trial since ${e.start_date}${deltaTxt})`));
      ul.append(li);
    }
    habSec.append(ul);
    host.append(habSec);
  }

  // 7. Optional Lab Results (omitted by default; shown when Flagged only or All labs is selected)
  const labs = doc.recent_labs || [];
  if (doc.labs_mode && doc.labs_mode !== "none") {
    const labSec = makeSection(doc.labs_mode === "abnormal" ? "Flagged Lab Results" : "Recent Lab Results");
    if (labs.length) {
      const wrap = document.createElement("div");
      wrap.className = "table-wrapper";
      const tbl = document.createElement("table");
      tbl.className = "doctor-table";
      const thead = document.createElement("thead");
      const trH = document.createElement("tr");
      for (const col of ["Date", "Biomarker", "Result", "Flag"]) {
        const th = document.createElement("th");
        th.scope = "col";
        th.textContent = col;
        trH.append(th);
      }
      thead.append(trH);
      const tbody = document.createElement("tbody");
      for (const lb of labs) {
        const tr = document.createElement("tr");
        const tdDate = document.createElement("td");
        tdDate.className = "num";
        tdDate.textContent = lb.test_date || "";
        const tdBio = document.createElement("td");
        const bioStrong = document.createElement("strong");
        bioStrong.textContent = lb.biomarker || "";
        tdBio.append(bioStrong);
        if (lb.notes) {
          const nt = document.createElement("div");
          nt.className = "muted tiny";
          nt.textContent = lb.notes;
          tdBio.append(nt);
        }
        const tdVal = document.createElement("td");
        tdVal.className = "num";
        const valText = lb.value_text || (lb.value_num != null ? String(lb.value_num) : "—");
        const refParts =
          lb.ref_low != null && lb.ref_high != null
            ? ` (ref ${lb.ref_low}–${lb.ref_high})`
            : lb.ref_high != null
              ? ` (ref <${lb.ref_high})`
              : lb.ref_low != null
                ? ` (ref >${lb.ref_low})`
                : "";
        tdVal.textContent = `${valText}${lb.unit ? ` ${lb.unit}` : ""}${refParts}`;
        const tdFlag = document.createElement("td");
        const fl = document.createElement("span");
        fl.className = `pill ${getLabFlagToneClass(lb.flag)}`;
        fl.textContent = formatLabFlagLabel(lb.flag);
        tdFlag.append(fl);
        tr.append(tdDate, tdBio, tdVal, tdFlag);
        tbody.append(tr);
      }
      tbl.append(thead, tbody);
      wrap.append(tbl);
      labSec.append(wrap);
    } else {
      const p = document.createElement("p");
      p.className = "muted tiny";
      p.textContent =
        doc.labs_mode === "abnormal" ? "No abnormal or flagged lab results." : "No lab results recorded.";
      labSec.append(p);
    }
    host.append(labSec);
  }
}
