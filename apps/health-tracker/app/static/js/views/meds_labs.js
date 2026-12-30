/* Health Tracker — Medications, Labs Table & Health Profile View */

import { makeUiIcon, showToast, tbIcon } from "toolbox-ui";
import { renderMiniSparkline } from "../../charts.js";
import { openAdvisorWithPrompt } from "../advisor.js";
import { apiJson, loadAllData, scheduleUndoableDelete } from "../api.js";
import { $, detectClientTimezone, localIsoDate, setText } from "../dom.js";
import {
  currentProfile,
  formatLabFlagLabel,
  formatMedScheduleLabel,
  formatWeight,
  formatWeightDelta,
  getLabFlagToneClass,
} from "../format.js";
import { openEditLabDialog, openEditMedDialog } from "../modals/editors.js";
import { CM_PER_IN, LB_PER_KG, pendingDeletes, state } from "../state.js";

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

export function renderMedsLabsProfile(prof) {
  const medsEl = $("meds-list");
  medsEl.replaceChildren();
  const visibleMeds = state.meds.filter((m) => !pendingDeletes.has(`med:${m.id}`));
  if (!visibleMeds.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No medications or supplements recorded.";
    medsEl.append(p);
  }
  for (const m of visibleMeds) {
    const row = document.createElement("div");
    row.className = "med-row";
    const top = document.createElement("div");
    top.className = "row-between";
    const left = document.createElement("div");
    const nameRow = document.createElement("div");
    nameRow.className = "row-inline";
    const name = document.createElement("strong");
    name.textContent = `${m.name} ${m.dose}`.trim();
    nameRow.append(name);
    if (m.active) {
      const adh = computeMedAdherence30d(m, state.medEvents);
      const adhPill = document.createElement("span");
      adhPill.className = `pill med-adherence-badge num${adh.cls ? ` ${adh.cls}` : ""}`;
      adhPill.textContent = adh.text;
      nameRow.append(adhPill);
    } else {
      const stoppedPill = document.createElement("span");
      stoppedPill.className = "pill";
      stoppedPill.textContent = "Stopped";
      nameRow.append(stoppedPill);
    }
    const meta = document.createElement("div");
    meta.className = "muted";
    meta.style.fontSize = "0.8rem";
    const kindLabel = m.kind === "supplement" ? "Supplement" : "Medication";
    const schedLabel = formatMedScheduleLabel(m.schedule_slot, m.schedule_day);
    meta.textContent = `${kindLabel} · ${schedLabel} · Started ${m.started_on}${m.ended_on ? ` · Ended ${m.ended_on}` : ""}`;
    left.append(nameRow, meta);

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditMedDialog(m));

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "btn btn-sm";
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
    row.append(top);
    medsEl.append(row);
  }

  renderLabsTable();

  // Dirty-guard Profile fields so background refreshes never clobber unsaved user edits
  if (state.profileDirty) return;

  const units = prof.units || "us";
  $("prof-age").value = prof.age ?? "";
  $("prof-sex").value = prof.sex ?? "";
  $("prof-units").value = units;
  updateProfileUnitLabels(units);
  $("prof-height").value =
    prof.height_in != null
      ? units === "metric"
        ? (Number(prof.height_in) * CM_PER_IN).toFixed(1)
        : prof.height_in
      : "";
  const pinnedTz = (prof.timezone || "").trim();
  const deviceTz = detectClientTimezone();
  $("prof-tz").value = pinnedTz;
  $("prof-tz").placeholder = deviceTz ? `Auto (${deviceTz})` : "Auto (device timezone)";
  const tzHint = $("prof-tz-hint");
  if (tzHint) {
    if (!pinnedTz) {
      tzHint.textContent = deviceTz
        ? `Following device timezone automatically (${deviceTz}).`
        : "Following device timezone automatically.";
      tzHint.className = "muted";
    } else if (deviceTz && pinnedTz !== deviceTz) {
      tzHint.textContent = `Pinned to ${pinnedTz} (device: ${deviceTz}). Select Auto to follow device.`;
      tzHint.className = "text-warm";
    } else {
      tzHint.textContent = `Pinned to ${pinnedTz}. Click Auto to follow your device when traveling.`;
      tzHint.className = "muted";
    }
  }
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
  $("prof-notes").value = prof.health_notes || "";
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
  head.className = "doctor-brief-head";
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
    card.className = "doctor-kpi-card";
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
    sec.className = "doctor-section";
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
    emptyQ.textContent = "None queued yet — add questions in Settings or via the AI Advisor.";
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
      if (m.started_on) {
        const st = document.createElement("div");
        st.className = "muted tiny";
        st.textContent = `Since ${m.started_on}`;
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
