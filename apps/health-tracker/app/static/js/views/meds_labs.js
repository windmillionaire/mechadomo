/* Health Tracker — Medications, Labs Table & Health Profile View */

import {
  disableAutofill,
  makeUiIcon,
  scrollIntoViewSafe,
  showToast,
  sortRows,
  tbIcon,
  wireSortableTable,
} from "toolbox-ui";
import { renderDoctorFlowsheetSvg, renderMiniSparkline, renderPostDoseObjectiveChart } from "../../charts.js";
import { openAdvisorWithPrompt } from "../advisor.js";
import { apiJson, loadAllData, loadMedResponse, scheduleUndoableDelete } from "../api.js";
import { $, activeTodayIso, addIsoDays, confirmAction, localIsoDate, setText, weekdayMetaForIso } from "../dom.js";
import {
  computeLabDeltaMagnitude,
  currentProfile,
  formatClockTime,
  formatLabFlagLabel,
  formatMedScheduleLabel,
  formatStatusLabel,
  formatWeight,
  formatWeightDelta,
  getLabFlagSeverity,
  getLabFlagToneClass,
  inferOutcomeLagDaysClient,
  lbToDisplay,
} from "../format.js";
import { openEditInterventionDialog, openEditLabDialog, openEditMedDialog } from "../modals/editors.js";
import { CM_PER_IN, LB_PER_KG, LOWER_IS_BETTER_METRICS, METRIC_LABELS, appHooks, pendingDeletes, state } from "../state.js";

/** @type {import("toolbox-ui").SortableTableController | null} */
let labsTableSortCtrl = null;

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

function makeInlineArrow() {
  const wrap = document.createElement("span");
  wrap.className = "inline-arrow-icon";
  wrap.setAttribute("aria-hidden", "true");
  wrap.append(tbIcon("arrow-right", 13));
  return wrap;
}

/**
 * Append text segments separated by an optically centered arrow-right icon.
 * @param {HTMLElement} parent
 * @param {string[]} parts
 */
function appendArrowParts(parent, parts) {
  parts.forEach((part, idx) => {
    if (idx > 0) parent.append(makeInlineArrow());
    parent.append(document.createTextNode(part));
  });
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
    if (!iv.regimen_id) continue;
    const st = String(iv.status || "");
    if (!["testing", "playbook", "archived"].includes(st)) continue;
    const ivStart = String(iv.start_date || "").slice(0, 10);
    const gradDt = String(iv.graduated_at || "").slice(0, 10);
    if (ivStart && ivStart > start && ivStart <= end) {
      events.push(`${iv.title} started ${fmtShortMonthDay(ivStart)}`);
    } else if (st === "playbook" && gradDt && gradDt > start && gradDt <= end) {
      events.push(`${iv.title} proven ${fmtShortMonthDay(gradDt)}`);
    }
  }
  return events;
}

export function renderLabsTable() {
  const labsEl = $("labs-list");
  if (!labsEl) return;
  labsTableSortCtrl?.destroy();
  labsTableSortCtrl = null;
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
    del.className = "btn-icon btn-icon-ghost btn-icon-danger lab-del-btn";
    del.append(tbIcon("trash", "sm"));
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
      const prevDraw = draws[1] || null;
      rowsToRender.push({
        key,
        latest,
        draws,
        prevDraw,
        deltaTxt: formatLabDelta(latest, prevDraw),
        deltaMag: computeLabDeltaMagnitude(latest, prevDraw),
        flagSeverity: getLabFlagSeverity(latest.flag),
      });
    }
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
      const draws = groupedMap.get(key) || [lb];
      const drawIdx = draws.findIndex((d) => d.id === lb.id);
      const prevDraw = drawIdx >= 0 ? draws[drawIdx + 1] || null : null;
      return {
        key: `${key}:${lb.id}`,
        latest: lb,
        draws,
        prevDraw,
        deltaTxt: formatLabDelta(lb, prevDraw),
        deltaMag: computeLabDeltaMagnitude(lb, prevDraw),
        flagSeverity: getLabFlagSeverity(lb.flag),
      };
    });
  }

  // Baseline deterministic tie-break order before applying active column sort
  rowsToRender.sort(
    (a, b) =>
      String(b.latest.test_date || "").localeCompare(String(a.latest.test_date || "")) ||
      String(a.latest.panel_name || "").localeCompare(String(b.latest.panel_name || "")) ||
      String(a.latest.biomarker || "").localeCompare(String(b.latest.biomarker || "")),
  );

  const validSortKeys = new Set(["biomarker", "date", "flag", "delta"]);
  const activeSortKey = validSortKeys.has(state.labsSort?.key) ? state.labsSort.key : "date";
  const activeSortDir = state.labsSort?.direction === "ascending" ? "ascending" : "descending";
  const sortTypeForKey = (k) => (k === "biomarker" ? "text" : k === "date" ? "date" : "number");
  rowsToRender = sortRows(rowsToRender, {
    type: sortTypeForKey(activeSortKey),
    direction: activeSortDir,
    getValue: (item) => {
      if (activeSortKey === "biomarker") return String(item.latest.biomarker || "");
      if (activeSortKey === "date") return String(item.latest.test_date || "");
      if (activeSortKey === "flag") return item.flagSeverity;
      if (activeSortKey === "delta") return item.deltaMag;
      return "";
    },
  });

  const bioTabLbl = $("labs-subview-bio-label");
  if (bioTabLbl) {
    bioTabLbl.textContent = rowsToRender.length ? `Biomarkers (${rowsToRender.length})` : "Biomarkers";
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
  wrap.setAttribute("aria-labelledby", "labs-table-caption");

  const dateColLabel = latestOnly ? "Latest Date" : "Date";
  // 5 semantic desktop columns so Actions never clips beside the open AI Advisor
  const columns = [
    { label: "Biomarker", sortKey: "biomarker", sortType: "text", defaultDir: "ascending" },
    { label: "Value", sortKey: "delta", sortType: "number", defaultDir: "descending", num: true },
    { label: "Ref Range", num: true },
    { label: "Flag", sortKey: "flag", sortType: "number", defaultDir: "descending" },
    { label: "", actions: true },
  ];
  const sortSpecs = [
    { label: "Biomarker", sortKey: "biomarker", sortType: "text", defaultDir: "ascending" },
    { label: dateColLabel, sortKey: "date", sortType: "date", defaultDir: "descending" },
    { label: "Delta", sortKey: "delta", sortType: "number", defaultDir: "descending" },
    { label: "Flag", sortKey: "flag", sortType: "number", defaultDir: "descending" },
  ];

  // Compact narrow-viewport sort chip bar (shown only when @container < 560px hides thead)
  const mobileSortBar = document.createElement("div");
  mobileSortBar.className = "tb-chip-bar h-scroll-fade labs-mobile-sort";
  mobileSortBar.setAttribute("role", "group");
  mobileSortBar.setAttribute("aria-label", "Sort lab results");
  const mobileSortLbl = document.createElement("span");
  mobileSortLbl.className = "labs-mobile-sort-label";
  mobileSortLbl.textContent = "Sort:";
  mobileSortBar.append(mobileSortLbl);

  /** @type {HTMLButtonElement[]} */
  const mobileSortChips = [];
  const syncMobileSortChips = () => {
    for (const chip of mobileSortChips) {
      const isAct = chip.dataset.sortKey === state.labsSort.key;
      chip.setAttribute("aria-pressed", String(isAct));
      if (isAct) chip.dataset.sortDir = state.labsSort.direction;
      else delete chip.dataset.sortDir;
    }
  };

  /** @type {(key: string, direction: "ascending" | "descending", type: string) => void} */
  let applyDomSort = () => {};

  for (const col of sortSpecs) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "tb-chip";
    chip.dataset.sortKey = col.sortKey;
    const txt = document.createElement("span");
    txt.textContent = col.label;
    chip.append(txt, tbIcon("chevron-down", { size: "sm", className: "tb-sort-icon" }));
    chip.addEventListener("click", () => {
      if (labsTableSortCtrl?.sortBy(col.sortKey)) return;
      const nextDir =
        state.labsSort.key === col.sortKey
          ? state.labsSort.direction === "ascending"
            ? "descending"
            : "ascending"
          : /** @type {"ascending" | "descending"} */ (col.defaultDir);
      applyDomSort(col.sortKey, nextDir, col.sortType);
    });
    mobileSortChips.push(chip);
    mobileSortBar.append(chip);
  }
  syncMobileSortChips();

  const table = document.createElement("table");
  table.id = "labs-table";
  table.className = "labs-table";
  const caption = document.createElement("caption");
  caption.id = "labs-table-caption";
  caption.className = "visually-hidden";
  caption.textContent = "Lab results";
  table.append(caption);

  const thead = document.createElement("thead");
  const htr = document.createElement("tr");
  for (const col of columns) {
    const th = document.createElement("th");
    th.scope = "col";
    if (col.num) th.className = "num";
    if (col.actions) {
      th.className = "lab-actions-col";
      const sr = document.createElement("span");
      sr.className = "visually-hidden";
      sr.textContent = "Actions";
      th.append(sr);
    } else if (col.sortKey) {
      th.dataset.sortKey = col.sortKey;
      th.dataset.sortType = col.sortType;
      th.dataset.sortDefault = col.defaultDir;
      if (activeSortKey === col.sortKey) {
        th.setAttribute("aria-sort", activeSortDir);
      }
      const sortBtn = document.createElement("button");
      sortBtn.type = "button";
      sortBtn.className = `tb-sort-btn${col.num ? " num" : ""}`;
      sortBtn.setAttribute("commandfor", "labs-table");
      sortBtn.setAttribute("command", "--sort");
      sortBtn.setAttribute("aria-description", "Sortable");
      sortBtn.dataset.sortKey = col.sortKey;
      sortBtn.dataset.sortType = col.sortType;
      sortBtn.dataset.sortDefault = col.defaultDir;
      const sortLbl = document.createElement("span");
      sortLbl.textContent = col.label;
      sortBtn.append(sortLbl);
      th.append(sortBtn);
    } else {
      th.textContent = col.label;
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
    tr.dataset.labParent = item.key;
    tr.dataset.sortBiomarker = String(lb.biomarker || "");
    tr.dataset.sortDate = String(lb.test_date || "");
    tr.dataset.sortFlag = String(item.flagSeverity);
    tr.dataset.sortDelta = item.deltaMag !== null ? String(item.deltaMag) : "";
    const flagToneCls = getLabFlagToneClass(lb.flag);
    if (flagToneCls === "pill-warn" || flagToneCls === "pill-danger") {
      tr.dataset.flagged = flagToneCls === "pill-danger" ? "danger" : "warn";
    }
    if (isExpanded) tr.className = "lab-row-expanded";

    const thBio = document.createElement("th");
    thBio.scope = "row";
    thBio.className = "lab-bio-cell";
    const bioHead = document.createElement("div");
    bioHead.className = "lab-bio-head";
    const bioName = document.createElement("span");
    bioName.className = "strong lab-bio-name";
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

    const bioSub = document.createElement("div");
    bioSub.className = "muted lab-bio-sub num";
    const panelTxt = lb.panel_name || "General";
    const timeEl = document.createElement("time");
    timeEl.dateTime = String(lb.test_date || "");
    timeEl.textContent = fmtShortIsoDate(lb.test_date);
    bioSub.append(document.createTextNode(`${panelTxt} · `), timeEl);
    thBio.append(bioSub);

    if (lb.notes) {
      const noteEl = document.createElement("div");
      noteEl.className = "muted lab-note";
      noteEl.textContent = lb.notes;
      thBio.append(noteEl);
    }

    const tdVal = document.createElement("td");
    tdVal.className = "num lab-value-cell";
    tdVal.dataset.label = "Value";
    const valWrap = document.createElement("div");
    valWrap.className = "lab-val-cell";
    const valMain = document.createElement("div");
    valMain.className = "lab-val-main";
    const valSpan = document.createElement("strong");
    const valStr = lb.value_text || (lb.value_num !== null && lb.value_num !== undefined ? String(lb.value_num) : "");
    valSpan.textContent = `${valStr} ${lb.unit || ""}`.trim() || "—";
    valMain.append(valSpan);
    if (item.deltaTxt && item.prevDraw) {
      const dEl = document.createElement("span");
      dEl.className = "lab-delta num";
      dEl.textContent = item.deltaTxt;
      dEl.title = `Change since ${item.prevDraw.test_date} (${item.prevDraw.value_text || item.prevDraw.value_num})`;
      valMain.append(dEl);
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
    tdRef.className = "num muted lab-ref-td";
    tdRef.dataset.label = "Ref Range";
    const refCell = document.createElement("div");
    refCell.className = "lab-ref-cell";
    const refStr = formatRefRange(lb);
    const refTxt = document.createElement("span");
    refTxt.className = "lab-ref-text";
    if (refStr !== "—") {
      const refPref = document.createElement("span");
      refPref.className = "lab-ref-prefix";
      refPref.textContent = "Ref ";
      refTxt.append(refPref, document.createTextNode(refStr));
    } else {
      refTxt.textContent = refStr;
    }
    refCell.append(refTxt);
    const rangeBar = buildLabRangeBar(lb);
    if (rangeBar) refCell.append(rangeBar);
    tdRef.append(refCell);

    const tdFlag = document.createElement("td");
    tdFlag.className = "lab-flag-cell";
    tdFlag.dataset.label = "Flag";
    const pill = document.createElement("span");
    pill.className = `pill ${flagToneCls}`;
    pill.textContent = formatLabFlagLabel(lb.flag);
    tdFlag.append(pill);

    const tdAct = document.createElement("td");
    tdAct.className = "lab-actions";
    tdAct.dataset.label = "Actions";
    tdAct.append(makeLabActionWrap(lb, draws));

    tr.append(thBio, tdVal, tdRef, tdFlag, tdAct);
    tbody.append(tr);

    if (isExpanded) {
      const hRow = document.createElement("tr");
      hRow.className = "lab-history-row";
      hRow.dataset.labParentRef = item.key;
      const hCell = document.createElement("td");
      hCell.colSpan = columns.length;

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
          spanBadge.className = `pill num inline-arrow-seq${intervalEvents.length ? " pill-accent" : ""}`;
          appendArrowParts(spanBadge, [
            fmtShortMonthDay(prev.test_date),
            `${fmtShortMonthDay(d.test_date)}${spanDays != null ? ` (${spanDays}d)` : ""}`,
          ]);
          const desc = document.createElement("span");
          desc.className = intervalEvents.length ? "lab-interval-text" : "muted lab-interval-text";
          desc.textContent = intervalEvents.length
            ? intervalEvents.slice(0, 4).join(" · ")
            : "No regimen or trial changes logged during this interval";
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
  wrap.append(mobileSortBar, table);
  labsEl.append(wrap);

  applyDomSort = (key, direction, type) => {
    state.labsSort = { key, direction };
    const parentRows = Array.from(
      /** @type {NodeListOf<HTMLTableRowElement>} */ (tbody.querySelectorAll("tr[data-lab-parent]")),
    );
    /** @type {Map<HTMLTableRowElement, HTMLTableRowElement | null>} */
    const detailByParent = new Map();
    for (const row of parentRows) {
      const next = row.nextElementSibling;
      detailByParent.set(
        row,
        next instanceof HTMLTableRowElement && next.classList.contains("lab-history-row") ? next : null,
      );
    }
    const sortedParents = sortRows(parentRows, {
      type,
      direction,
      getValue: (row) => {
        if (key === "biomarker") return row.dataset.sortBiomarker ?? "";
        if (key === "date") return row.dataset.sortDate ?? "";
        if (key === "flag") return row.dataset.sortFlag ?? "";
        if (key === "delta") return row.dataset.sortDelta === "" ? null : Number(row.dataset.sortDelta);
        return "";
      },
    });
    const moveFn = /** @type {((node: Node, before: Node | null) => void) | undefined} */ (
      /** @type {any} */ (tbody).moveBefore
    );
    const moveToEnd = (node) => {
      if (typeof moveFn === "function") moveFn.call(tbody, node, null);
      else tbody.append(node);
    };
    for (const row of sortedParents) {
      moveToEnd(row);
      const detailRow = detailByParent.get(row);
      if (detailRow) moveToEnd(detailRow);
    }
    syncMobileSortChips();
  };

  labsTableSortCtrl = wireSortableTable(table, {
    domSort: false,
    announce: true,
    onSort: ({ key, direction, type }) => {
      applyDomSort(key, direction, type);
    },
  });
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

function renderRegimenSummaryStrip(activeMedsAll, trialsByRegimen) {
  const host = $("meds-summary-kpis");
  if (!host) return;
  host.replaceChildren();
  if (!activeMedsAll.length && !state.meds.length) {
    host.hidden = true;
    return;
  }
  host.hidden = false;

  const medCnt = activeMedsAll.filter((m) => m.kind !== "supplement").length;
  const suppCnt = activeMedsAll.filter((m) => m.kind === "supplement").length;

  // Aggregate 30d scheduled adherence across active non-PRN meds
  const todayStr = activeTodayIso();
  const [ty, tm, td] = todayStr.split("-").map(Number);
  const todayDt = new Date(ty, tm - 1, td);
  const cutoffStr = addIsoDays(todayStr, -29);
  let takenTotal = 0;
  let expectedTotal = 0;
  for (const m of activeMedsAll) {
    if (m.schedule_slot === "prn") continue;
    const distinctDays = new Set(
      (state.medEvents || [])
        .filter(
          (ev) =>
            ev.regimen_id === m.id &&
            (ev.status || "taken") === "taken" &&
            String(ev.local_date || "").slice(0, 10) >= cutoffStr,
        )
        .map((ev) => String(ev.local_date || "").slice(0, 10)),
    ).size;
    let daysActive = 30;
    if (m.started_on && m.started_on.length >= 10) {
      const [sy, sm, sd] = m.started_on.slice(0, 10).split("-").map(Number);
      const startDt = new Date(sy, sm - 1, sd);
      if (!Number.isNaN(startDt.getTime())) {
        daysActive = Math.max(1, Math.min(30, Math.floor((todayDt.getTime() - startDt.getTime()) / 86400000) + 1));
      }
    }
    const exp = m.schedule_slot === "weekly" ? Math.max(1, Math.min(4, Math.ceil(daysActive / 7))) : daysActive;
    takenTotal += Math.min(distinctDays, exp);
    expectedTotal += exp;
  }
  const adhPct = expectedTotal > 0 ? Math.min(100, Math.round((takenTotal / expectedTotal) * 100)) : null;

  // Active linked trials breakdown
  let activeTrialCnt = 0;
  let vitalTrialCnt = 0;
  let labTrialCnt = 0;
  for (const m of activeMedsAll) {
    const tr = trialsByRegimen.get(m.id);
    if (tr && tr.status === "testing") {
      activeTrialCnt += 1;
      if (tr.target_biomarker) labTrialCnt += 1;
      else vitalTrialCnt += 1;
    }
  }

  const makeTile = (label, value, sub) => {
    const tile = document.createElement("div");
    tile.className = "regimen-kpi-tile";
    const lbl = document.createElement("span");
    lbl.className = "kpi-label";
    lbl.textContent = label;
    const val = document.createElement("span");
    val.className = "regimen-kpi-val num";
    val.textContent = value;
    const subEl = document.createElement("span");
    subEl.className = "tiny muted num";
    subEl.textContent = sub;
    tile.append(lbl, val, subEl);
    return tile;
  };

  const splitBits = [];
  if (medCnt) splitBits.push(`${medCnt} med${medCnt === 1 ? "" : "s"}`);
  if (suppCnt) splitBits.push(`${suppCnt} supp`);
  host.append(
    makeTile(
      "Active",
      `${activeMedsAll.length} item${activeMedsAll.length === 1 ? "" : "s"}`,
      splitBits.length ? splitBits.join(" · ") : "None active",
    ),
    makeTile(
      "30d Rate",
      adhPct != null ? `${adhPct}%` : "—",
      expectedTotal > 0 ? `${takenTotal}/${expectedTotal} doses` : "No scheduled doses",
    ),
    makeTile(
      "Trials",
      `${activeTrialCnt}`,
      activeTrialCnt
        ? [
            vitalTrialCnt ? `${vitalTrialCnt} vital` : "",
            labTrialCnt ? `${labTrialCnt} lab` : "",
          ]
            .filter(Boolean)
            .join(" · ")
        : "None active",
    ),
  );
}

function buildMarBarcode(med, medEvents, anyLogDates) {
  const todayStr = activeTodayIso();
  const days = [];
  for (let offset = 29; offset >= 0; offset -= 1) {
    days.push(addIsoDays(todayStr, -offset));
  }

  const eventsByDate = new Map();
  for (const ev of medEvents || []) {
    if (ev.regimen_id !== med.id) continue;
    const ds = String(ev.local_date || "").slice(0, 10);
    if (!ds) continue;
    if (!eventsByDate.has(ds)) eventsByDate.set(ds, []);
    eventsByDate.get(ds).push(ev);
  }

  const rawSteps = [...(med.dose_history || [])].sort((a, b) =>
    String(a.effective_on || "").localeCompare(String(b.effective_on || "")),
  );
  const stepByDate = new Map();
  rawSteps.forEach((st, idx) => {
    const eff = String(st.effective_on || "").slice(0, 10);
    if (!eff) return;
    if (idx > 0) {
      stepByDate.set(eff, {
        prevDose: rawSteps[idx - 1]?.dose || "",
        nextDose: st.dose || "",
        reason: st.change_reason || "",
      });
    }
  });

  const doseForDate = (ds) => {
    let chosen = "";
    for (const st of rawSteps) {
      const eff = String(st.effective_on || "").slice(0, 10);
      if (eff && eff <= ds) {
        if (st.dose) chosen = st.dose;
      } else if (eff > ds) {
        break;
      }
    }
    return chosen || med.dose || "";
  };

  const startedOn = String(med.started_on || "").slice(0, 10);
  const isDailyScheduled = !["prn", "weekly"].includes(String(med.schedule_slot || "morning"));

  const isCoarsePointer =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(pointer: coarse)").matches;

  const cellInfos = days.map((ds) => {
    const dayEvs = eventsByDate.get(ds) || [];
    const takenEv = dayEvs.find((e) => (e.status || "taken") === "taken") || null;
    const missedEv = dayEvs.find((e) => e.status === "missed" || e.status === "skipped") || null;
    const isPre = Boolean(startedOn && ds < startedOn);
    let cellState = "unlogged";
    if (takenEv) cellState = "taken";
    else if (isPre) cellState = "pre";
    else if (missedEv) cellState = "missed";
    else if (isDailyScheduled && ds < todayStr && anyLogDates.has(ds)) cellState = "missed";

    const doseTxt = (takenEv?.dose || doseForDate(ds) || "").trim();
    const rawTime = String(takenEv?.taken_at || "");
    const clockTxt = rawTime.includes("T") ? formatClockTime(rawTime.split("T", 2)[1].slice(0, 5)) : "";
    const stepInfo = stepByDate.get(ds) || null;
    return { ds, cellState, doseTxt, clockTxt, stepInfo };
  });

  const takenDaysCnt = cellInfos.filter((c) => c.cellState === "taken").length;
  const activeDaysCnt = cellInfos.filter((c) => c.cellState !== "pre").length;

  const box = document.createElement("div");
  box.className = "mar-box";

  const head = document.createElement("div");
  head.className = "mar-head";
  const headLeft = document.createElement("span");
  headLeft.className = "muted mar-head-title";
  const strongHead = document.createElement("strong");
  strongHead.textContent = isCoarsePointer
    ? `30-Day Adherence (${fmtShortMonthDay(days[0])} – ${fmtShortMonthDay(days[days.length - 1])})`
    : "30-Day MAR Adherence";
  headLeft.append(strongHead);
  const inWinSteps = days.filter((d) => stepByDate.has(d));
  if (!isCoarsePointer && inWinSteps.length) {
    const lastStepDate = inWinSteps[inWinSteps.length - 1];
    const stInfo = stepByDate.get(lastStepDate);
    headLeft.classList.add("inline-arrow-seq");
    if (stInfo.prevDose) {
      headLeft.append(document.createTextNode(` · purple tick marks ${fmtShortMonthDay(lastStepDate)} step (`));
      appendArrowParts(headLeft, [String(stInfo.prevDose), String(stInfo.nextDose)]);
      headLeft.append(document.createTextNode(")"));
    } else {
      headLeft.append(document.createTextNode(` · purple tick marks ${fmtShortMonthDay(lastStepDate)} step (${stInfo.nextDose})`));
    }
  }
  const headRight = document.createElement("span");
  headRight.className = "tiny muted num";
  headRight.textContent = isCoarsePointer
    ? `${takenDaysCnt}/${activeDaysCnt}d`
    : `${fmtShortMonthDay(days[0])} – ${fmtShortMonthDay(days[days.length - 1])}`;
  head.append(headLeft, headRight);

  const strip = document.createElement("div");
  strip.className = `mar-strip${isCoarsePointer ? " is-visual" : ""}`;
  strip.setAttribute("role", isCoarsePointer ? "img" : "group");
  strip.setAttribute(
    "aria-label",
    isCoarsePointer
      ? `30-day adherence for ${med.name}: ${takenDaysCnt} of ${activeDaysCnt} days taken`
      : `30-day adherence for ${med.name}`,
  );

  const readout = document.createElement("div");
  readout.className = "mar-readout num";
  readout.setAttribute("role", "status");
  readout.setAttribute("aria-live", "polite");

  const defaultReadout = () => {
    readout.replaceChildren();
    const l = document.createElement("span");
    l.textContent = "Select any day cell to inspect dose and logged time.";
    const r = document.createElement("span");
    r.textContent = "Green = taken · rose = missed · hollow = unlogged";
    readout.append(l, r);
  };

  const renderCellReadout = (info) => {
    readout.replaceChildren();
    const left = document.createElement("span");
    const dtStrong = document.createElement("strong");
    dtStrong.textContent = fmtShortMonthDay(info.ds);
    let detail = "";
    if (info.cellState === "taken") {
      detail = `: Taken${info.doseTxt ? ` ${info.doseTxt}` : ""}${info.clockTxt ? ` at ${info.clockTxt}` : ""}`;
    } else if (info.cellState === "missed") {
      detail = `: Missed${info.doseTxt ? ` (${info.doseTxt})` : ""}`;
    } else if (info.cellState === "pre") {
      detail = ": Before regimen start";
    } else {
      detail = info.ds === todayStr ? ": Not yet logged today" : `: Unlogged${info.doseTxt ? ` (${info.doseTxt})` : ""}`;
    }
    left.append(dtStrong, document.createTextNode(detail));
    const right = document.createElement("span");
    if (info.stepInfo) {
      right.className = "inline-arrow-seq";
      if (info.stepInfo.prevDose) {
        right.append(document.createTextNode("Dose step: "));
        appendArrowParts(right, [String(info.stepInfo.prevDose), String(info.stepInfo.nextDose)]);
        if (info.stepInfo.reason) right.append(document.createTextNode(` (${info.stepInfo.reason})`));
      } else {
        right.textContent = `Dose step: ${info.stepInfo.nextDose}${info.stepInfo.reason ? ` (${info.stepInfo.reason})` : ""}`;
      }
    } else if (!isCoarsePointer) {
      right.textContent = info.ds;
    }
    readout.append(left);
    if (right.textContent || right.childNodes.length) readout.append(right);
  };

  const selectedDate = state.medMarSelected[med.id] || (isCoarsePointer ? todayStr : "");
  let sevenDayRow = null;

  if (isCoarsePointer) {
    // Non-interactive 30-day visual spark-strip + 7-day interactive 44px tap row
    for (const info of cellInfos) {
      const bar = document.createElement("span");
      bar.className = `mar-cell is-${info.cellState}${info.stepInfo ? " has-step" : ""}`;
      bar.setAttribute("aria-hidden", "true");
      strip.append(bar);
    }

    sevenDayRow = document.createElement("div");
    sevenDayRow.className = "mar-7d-row";
    sevenDayRow.setAttribute("role", "group");
    sevenDayRow.setAttribute("aria-label", `Last 7 days for ${med.name}`);
    const recent7 = cellInfos.slice(-7);
    const dayBtns = [];
    for (const info of recent7) {
      const isToday = info.ds === todayStr;
      const isSel = selectedDate === info.ds;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `mar-day-btn${isToday ? " is-today" : ""}`;
      btn.setAttribute("aria-pressed", String(isSel));
      const ariaStatus =
        info.cellState === "taken"
          ? `Taken${info.doseTxt ? ` ${info.doseTxt}` : ""}${info.clockTxt ? ` at ${info.clockTxt}` : ""}`
          : info.cellState === "missed"
            ? "Missed"
            : info.cellState === "pre"
              ? "Pre-start"
              : "Unlogged";
      btn.setAttribute("aria-label", `${isToday ? "Today" : fmtShortMonthDay(info.ds)}: ${ariaStatus}`);

      const dayLbl = document.createElement("span");
      dayLbl.className = "mar-day-lbl";
      dayLbl.textContent = isToday ? "Today" : weekdayMetaForIso(info.ds).short;

      const sq = document.createElement("span");
      sq.className = `mar-day-sq is-${info.cellState}`;
      sq.setAttribute("aria-hidden", "true");

      btn.append(dayLbl, sq);
      btn.addEventListener("click", () => {
        state.medMarSelected[med.id] = info.ds;
        for (const b of dayBtns) b.setAttribute("aria-pressed", String(b === btn));
        renderCellReadout(info);
      });
      dayBtns.push(btn);
      sevenDayRow.append(btn);
    }
  } else {
    const buttons = [];
    cellInfos.forEach((info, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `mar-cell is-${info.cellState}${info.stepInfo ? " has-step" : ""}`;
      const ariaStatus =
        info.cellState === "taken"
          ? `Taken${info.doseTxt ? ` ${info.doseTxt}` : ""}${info.clockTxt ? ` at ${info.clockTxt}` : ""}`
          : info.cellState === "missed"
            ? "Missed"
            : info.cellState === "pre"
              ? "Pre-start"
              : "Unlogged";
      btn.setAttribute(
        "aria-label",
        `${fmtShortMonthDay(info.ds)}: ${ariaStatus}${info.stepInfo ? `, dose changed to ${info.stepInfo.nextDose}` : ""}`,
      );
      const isSel = selectedDate === info.ds;
      btn.setAttribute("aria-pressed", String(isSel));
      const selectCell = () => {
        state.medMarSelected[med.id] = info.ds;
        for (const b of buttons) b.setAttribute("aria-pressed", String(b === btn));
        renderCellReadout(info);
      };
      btn.addEventListener("click", selectCell);
      btn.addEventListener("pointerenter", (ev) => {
        if (ev.pointerType === "mouse") renderCellReadout(info);
      });
      btn.addEventListener("keydown", (ev) => {
        if (ev.key === "ArrowRight" && idx + 1 < buttons.length) {
          ev.preventDefault();
          buttons[idx + 1].focus();
          buttons[idx + 1].click();
        } else if (ev.key === "ArrowLeft" && idx > 0) {
          ev.preventDefault();
          buttons[idx - 1].focus();
          buttons[idx - 1].click();
        }
      });
      buttons.push(btn);
      strip.append(btn);
    });
  }

  const activeInfo = selectedDate ? cellInfos.find((c) => c.ds === selectedDate) : null;
  if (activeInfo) renderCellReadout(activeInfo);
  else defaultReadout();

  box.append(head, strip);
  if (sevenDayRow) box.append(sevenDayRow);
  box.append(readout);
  return box;
}

function buildDefaultTrialSummary(trial, med) {
  if (trial.proven_effect_summary) return trial.proven_effect_summary;
  const doseTxt = med?.dose ? ` at ${med.dose}` : "";
  if (trial.lab_outcome) {
    const lo = trial.lab_outcome;
    if (lo.delta != null && lo.pre_draw && lo.post_draw) {
      const sign = lo.delta > 0 ? "+" : "";
      return `${sign}${lo.delta}${lo.unit ? ` ${lo.unit}` : ""} ${lo.biomarker} (${lo.pre_draw.value_text} → ${lo.post_draw.value_text})${doseTxt}`;
    }
    return `${lo.biomarker} tracked${doseTxt}`;
  }
  const effDelta = trial.adherent_delta ?? trial.delta;
  if (effDelta != null && trial.baseline_avg != null && (trial.adherent_avg != null || trial.during_avg != null)) {
    const sign = effDelta > 0 ? "+" : "";
    const afterVal = trial.adherent_avg ?? trial.during_avg;
    return `${sign}${formatTrialMetricVal(effDelta, trial.metric_unit)} ${trial.metric_label} (${trial.baseline_avg} → ${afterVal})${doseTxt}`;
  }
  return `${trial.title || med?.name || "Regimen"} confirmed helpful${doseTxt}`;
}

function buildTrialLifecycleSection(linkedTrial, med) {
  const frag = document.createDocumentFragment();
  const isLab = Boolean(linkedTrial.lab_outcome || linkedTrial.target_biomarker);
  const status = String(linkedTrial.status || "testing");
  const isGradForm =
    state.medInlineForm.id === med.id &&
    state.medInlineForm.kind === "graduate" &&
    state.medInlineForm.trialId === linkedTrial.id;
  const isArchiveForm =
    state.medInlineForm.id === med.id &&
    state.medInlineForm.kind === "archive" &&
    state.medInlineForm.trialId === linkedTrial.id;

  const bar = document.createElement("div");
  bar.className = `trial-lifecycle-bar${status === "playbook" ? " is-proven" : status === "archived" ? " is-archived" : ""}`;

  const meta = document.createElement("div");
  meta.className = "trial-lifecycle-meta num";
  const phaseStrong = document.createElement("strong");
  const subSpan = document.createElement("span");
  subSpan.className = "muted";

  if (status === "playbook") {
    phaseStrong.textContent = "Graduated to Proven Regimen";
    subSpan.textContent = linkedTrial.proven_effect_summary || (linkedTrial.graduated_at ? `Proven ${fmtShortMonthDay(linkedTrial.graduated_at)}` : "");
  } else if (status === "archived") {
    phaseStrong.textContent = "Archived Trial";
    subSpan.textContent = linkedTrial.outcome_notes || (linkedTrial.archived_at ? `Closed ${fmtShortMonthDay(linkedTrial.archived_at)}` : "");
  } else if (isLab) {
    phaseStrong.textContent = linkedTrial.lab_outcome?.post_draw
      ? "Lab Trial · Follow-up draw logged"
      : "Lab Trial · Awaiting follow-up draw";
    subSpan.textContent = linkedTrial.start_date ? `Started ${fmtShortMonthDay(linkedTrial.start_date)}` : "";
  } else {
    phaseStrong.textContent = `Trial · Day ${linkedTrial.days_active || 1} / ${linkedTrial.planned_days || 14}`;
    subSpan.textContent = linkedTrial.planned_end_date ? `Ends ${fmtShortMonthDay(linkedTrial.planned_end_date)}` : "";
  }
  meta.append(phaseStrong);
  if (subSpan.textContent) meta.append(subSpan);

  const actRow = document.createElement("div");
  actRow.className = "row-inline trial-lifecycle-actions";

  if (status === "testing") {
    const gradBtn = document.createElement("button");
    gradBtn.type = "button";
    gradBtn.className = "btn btn-ok btn-sm";
    gradBtn.textContent = isGradForm ? "Cancel" : "Graduate to Proven";
    gradBtn.addEventListener("click", () => {
      state.medInlineForm = isGradForm
        ? { id: null, kind: null, trialId: null }
        : { id: med.id, kind: "graduate", trialId: linkedTrial.id };
      renderMedsLabsProfile(currentProfile());
    });
    actRow.append(gradBtn);

    const extDays = isLab ? 90 : 14;
    const extBtn = document.createElement("button");
    extBtn.type = "button";
    extBtn.className = "btn btn-sm";
    extBtn.textContent = `Extend +${extDays}d`;
    extBtn.addEventListener("click", async () => {
      extBtn.disabled = true;
      const baseEnd =
        linkedTrial.planned_end_date && linkedTrial.planned_end_date >= localIsoDate()
          ? linkedTrial.planned_end_date
          : localIsoDate();
      const nextEnd = addIsoDays(baseEnd, extDays);
      try {
        await apiJson(`/api/interventions/${linkedTrial.id}`, {
          method: "PATCH",
          body: JSON.stringify({ planned_end_date: nextEnd }),
        });
        showToast(`Extended trial by +${extDays} days (ends ${fmtShortMonthDay(nextEnd)})`, { tone: "ok" });
        await loadAllData();
      } catch (err) {
        extBtn.disabled = false;
        showToast(`Could not extend trial: ${err.message}`, { tone: "danger" });
      }
    });
    actRow.append(extBtn);
  }

  const editTrialBtn = document.createElement("button");
  editTrialBtn.type = "button";
  editTrialBtn.className = "btn btn-ghost btn-sm";
  editTrialBtn.textContent = "Edit Trial";
  editTrialBtn.addEventListener("click", () => openEditInterventionDialog(linkedTrial));
  actRow.append(editTrialBtn);

  if (status !== "archived") {
    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "btn btn-danger-ghost btn-sm";
    closeBtn.textContent = isArchiveForm ? "Cancel" : "Close / Archive";
    closeBtn.addEventListener("click", () => {
      state.medInlineForm = isArchiveForm
        ? { id: null, kind: null, trialId: null }
        : { id: med.id, kind: "archive", trialId: linkedTrial.id };
      renderMedsLabsProfile(currentProfile());
    });
    actRow.append(closeBtn);
  }

  const delTrialBtn = document.createElement("button");
  delTrialBtn.type = "button";
  delTrialBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
  delTrialBtn.append(tbIcon("trash", "sm"));
  delTrialBtn.setAttribute("aria-label", `Delete trial for ${med.name}`);
  delTrialBtn.title = "Delete linked trial";
  delTrialBtn.addEventListener("click", () => {
    const snapshot = linkedTrial;
    scheduleUndoableDelete({
      key: `intervention:${linkedTrial.id}`,
      label: `trial "${linkedTrial.title}"`,
      deleteUrl: `/api/interventions/${linkedTrial.id}`,
      removeLocal: () => {
        if (state.dashboard?.interventions) {
          state.dashboard.interventions = state.dashboard.interventions.filter((x) => x.id !== linkedTrial.id);
        }
        renderMedsLabsProfile(currentProfile());
      },
      restoreLocal: () => {
        if (state.dashboard?.interventions && !state.dashboard.interventions.some((x) => x.id === snapshot.id)) {
          state.dashboard.interventions = [snapshot, ...state.dashboard.interventions];
        }
        renderMedsLabsProfile(currentProfile());
      },
      onCommitted: () => loadAllData(),
    });
  });
  actRow.append(delTrialBtn);

  bar.append(meta, actRow);
  frag.append(bar);

  if (isGradForm || isArchiveForm) {
    const form = document.createElement("form");
    form.className = "verdict-drawer";
    form.setAttribute("autocomplete", "off");

    const fieldWrap = document.createElement("div");
    fieldWrap.className = "field";
    const lbl = document.createElement("label");
    const inputId = `tv-${med.id}-${linkedTrial.id}`;
    lbl.htmlFor = inputId;
    lbl.textContent = isGradForm
      ? "Proven effect summary (saved to Regimen & Doctor Brief)"
      : "Trial outcome note (why closing)";
    const textIn = document.createElement("input");
    textIn.id = inputId;
    textIn.type = "text";
    textIn.maxLength = 300;
    textIn.placeholder = isGradForm ? "e.g. -1.1 wakeups/nt at 400 mg" : "e.g. No clear benefit after 3 weeks";
    textIn.value = isGradForm ? buildDefaultTrialSummary(linkedTrial, med) : linkedTrial.outcome_notes || "";
    disableAutofill(textIn);
    fieldWrap.append(lbl, textIn);
    form.append(fieldWrap);

    let alsoStopChk = null;
    if (isArchiveForm && med.active) {
      const chkLbl = document.createElement("label");
      chkLbl.className = "checkbox-inline";
      alsoStopChk = document.createElement("input");
      alsoStopChk.type = "checkbox";
      alsoStopChk.name = "also_stop_med";
      const chkSpan = document.createElement("span");
      chkSpan.textContent = `Also stop ${med.name} in active regimen`;
      chkLbl.append(alsoStopChk, chkSpan);
      form.append(chkLbl);
    }

    const foot = document.createElement("div");
    foot.className = "row-between";
    const hint = document.createElement("span");
    hint.className = "tiny muted";
    hint.textContent = "Saves to trial history and Doctor Visit Summary.";
    const btns = document.createElement("div");
    btns.className = "row-inline";
    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "btn btn-ghost btn-sm";
    cancelBtn.textContent = "Cancel";
    cancelBtn.addEventListener("click", () => {
      state.medInlineForm = { id: null, kind: null, trialId: null };
      renderMedsLabsProfile(currentProfile());
    });
    const submitBtn = document.createElement("button");
    submitBtn.type = "submit";
    submitBtn.className = isGradForm ? "btn btn-primary btn-sm" : "btn btn-danger btn-sm";
    submitBtn.textContent = isGradForm ? "Graduate to Proven" : "Archive Trial";
    btns.append(cancelBtn, submitBtn);
    foot.append(hint, btns);
    form.append(foot);

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      submitBtn.disabled = true;
      const noteTxt = textIn.value.trim();
      try {
        if (isGradForm) {
          await apiJson(`/api/interventions/${linkedTrial.id}/graduate`, {
            method: "POST",
            body: JSON.stringify({
              proven_effect_summary: noteTxt,
              outcome_notes: linkedTrial.outcome_notes || "",
            }),
          });
          showToast(`Graduated "${linkedTrial.title}" to Proven`, { tone: "ok" });
        } else {
          await apiJson(`/api/interventions/${linkedTrial.id}`, {
            method: "PATCH",
            body: JSON.stringify({
              status: "archived",
              outcome_notes: noteTxt,
            }),
          });
          if (alsoStopChk?.checked && med.active) {
            await apiJson(`/api/meds/${med.id}`, {
              method: "PATCH",
              body: JSON.stringify({ active: false, ended_on: localIsoDate() }),
            });
            showToast(`Archived trial & stopped ${med.name}`, { tone: "info" });
          } else {
            showToast(`Archived trial "${linkedTrial.title}"`, { tone: "info" });
          }
        }
        state.medInlineForm = { id: null, kind: null, trialId: null };
        await loadAllData();
      } catch (err) {
        submitBtn.disabled = false;
        showToast(`Could not save trial verdict: ${err.message}`, { tone: "danger" });
      }
    });
    frag.append(form);
  }

  return frag;
}

function formatRespMetricVal(m, rawVal, prof) {
  if (rawVal === null || rawVal === undefined) return "—";
  if (m.key === "weight_lb") {
    const disp = lbToDisplay(rawVal, prof);
    return disp != null ? disp.toFixed(1) : "—";
  }
  return String(rawVal);
}

function formatRespDeltaText(m, prof) {
  if (m.delta === null || m.delta === undefined) return "—";
  if (m.key === "weight_lb") {
    return formatWeightDelta(m.delta, prof) || "0";
  }
  const sign = m.delta > 0 ? "+" : "";
  const u = String(m.unit || "");
  if (!u) return `${sign}${m.delta}`;
  return u.startsWith("/") ? `${sign}${m.delta}${u}` : `${sign}${m.delta} ${u}`;
}

function formatEraCellVal(colKey, era, prof) {
  const val = era?.[colKey];
  if (!val) return "—";
  if (colKey === "am_bp" || colKey === "pm_bp") return `${val.avg_sys}/${val.avg_dia}`;
  if (colKey === "pulse" || colKey === "resting_hr") return `${val.avg} bpm`;
  if (colKey === "sleep_hours") return `${val.avg} hrs`;
  if (colKey === "awakenings") return `${val.avg} /nt`;
  if (colKey === "hrv_ms") return `${val.avg} ms`;
  if (colKey === "weight_lb") return formatWeight(val.avg, prof);
  if (colKey === "symptom_rate_wk") return `${val.rate} /wk`;
  return "—";
}

function buildDoseResponseWorkbench(med, prof) {
  const box = document.createElement("section");
  box.className = "dose-response-workbench";
  box.setAttribute("aria-label", `Dose-response workbench for ${med.name}`);

  const entry = state.medResponseByMed.get(med.id);
  if (!entry || (entry.loading && !entry.data)) {
    const sk = document.createElement("div");
    sk.className = "tb-skeleton dose-response-skeleton";
    sk.setAttribute("aria-busy", "true");
    sk.textContent = "Computing titration windows, dose eras, and objective timing…";
    box.append(sk);
    return box;
  }

  if (entry.error && !entry.data) {
    const errRow = document.createElement("div");
    errRow.className = "row-between";
    const p = document.createElement("span");
    p.className = "text-danger tiny";
    p.textContent = entry.error;
    const retryBtn = document.createElement("button");
    retryBtn.type = "button";
    retryBtn.className = "btn btn-secondary btn-sm";
    retryBtn.textContent = "Retry";
    retryBtn.addEventListener("click", () => loadMedResponse(med.id, { force: true }));
    errRow.append(p, retryBtn);
    box.append(errRow);
    return box;
  }

  const resp = entry.data;
  if (!resp) return box;

  // 1. Before vs. After Titration Step (±7d | ±14d)
  const steps = Array.isArray(resp.titration_steps) ? resp.titration_steps : [];
  if (steps.length) {
    const activeStep = steps.find((s) => s.effective_on === entry.stepDate) || steps[0];
    const span = entry.spanDays === 7 ? 7 : 14;
    const win = activeStep.windows?.[String(span)] || activeStep.windows?.["14"];

    const sub = document.createElement("div");
    sub.className = "dr-subcard";

    const head = document.createElement("div");
    head.className = "row-between";
    const titleWrap = document.createElement("div");
    const h4 = document.createElement("h4");
    h4.className = "dr-heading inline-arrow-seq";
    if (activeStep.is_start) {
      h4.textContent = `Before vs. After · ${med.name} Started ${activeStep.new_dose} (${fmtShortMonthDay(activeStep.effective_on)})`;
    } else {
      h4.append(document.createTextNode(`Before vs. After · ${med.name} `));
      appendArrowParts(h4, [String(activeStep.prev_dose || ""), String(activeStep.new_dose || "")]);
      h4.append(document.createTextNode(` (${fmtShortMonthDay(activeStep.effective_on)})`));
    }
    const subMeta = document.createElement("div");
    subMeta.className = "tiny muted num";
    if (win) {
      const rangeTxt = `${fmtShortMonthDay(win.pre_start)}–${fmtShortMonthDay(win.pre_end)} (${win.pre_logged_days}d logged) vs. ${fmtShortMonthDay(win.post_start)}–${fmtShortMonthDay(win.post_end)} (${win.post_logged_days}d logged)`;
      subMeta.textContent = activeStep.change_reason ? `${rangeTxt} · ${activeStep.change_reason}` : rangeTxt;
    }
    titleWrap.append(h4, subMeta);

    const spanSeg = document.createElement("div");
    spanSeg.className = "tb-segmented";
    spanSeg.setAttribute("role", "group");
    spanSeg.setAttribute("aria-label", "Before and after comparison window");
    for (const sVal of [7, 14]) {
      const b = document.createElement("button");
      b.type = "button";
      b.setAttribute("aria-pressed", String(span === sVal));
      const sp = document.createElement("span");
      sp.textContent = `±${sVal}d`;
      b.append(sp);
      b.addEventListener("click", () => {
        entry.spanDays = sVal;
        renderMedsLabsProfile(currentProfile());
      });
      spanSeg.append(b);
    }
    head.append(titleWrap, spanSeg);
    sub.append(head);

    if (steps.length > 1) {
      const stepBar = document.createElement("div");
      stepBar.className = "tb-chip-bar";
      stepBar.setAttribute("role", "group");
      stepBar.setAttribute("aria-label", "Select titration step");
      for (const st of steps) {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "tb-chip num";
        chip.setAttribute("aria-pressed", String(st.effective_on === activeStep.effective_on));
        const sp = document.createElement("span");
        sp.className = "inline-arrow-seq";
        if (st.is_start) {
          sp.textContent = `${fmtShortMonthDay(st.effective_on)}: Start ${st.new_dose}`;
        } else {
          sp.append(document.createTextNode(`${fmtShortMonthDay(st.effective_on)}: `));
          appendArrowParts(sp, [String(st.prev_dose || ""), String(st.new_dose || "")]);
        }
        chip.append(sp);
        chip.addEventListener("click", () => {
          entry.stepDate = st.effective_on;
          renderMedsLabsProfile(currentProfile());
        });
        stepBar.append(chip);
      }
      sub.append(stepBar);
    }

    const metrics = win?.metrics || [];
    if (metrics.length) {
      const baGrid = document.createElement("div");
      baGrid.className = "ba-grid";
      for (const m of metrics.slice(0, 8)) {
        const cell = document.createElement("div");
        cell.className = "ba-cell";
        const lbl = document.createElement("span");
        lbl.className = "ba-label";
        lbl.textContent = m.label + (m.lag_days ? ` (+${m.lag_days}d)` : "");

        const vals = document.createElement("div");
        vals.className = "ba-vals num";
        const prevSp = document.createElement("span");
        prevSp.className = "ba-prev";
        prevSp.textContent = formatRespMetricVal(m, m.pre_avg, prof);
        const arrSp = document.createElement("span");
        arrSp.className = "muted";
        arrSp.setAttribute("aria-hidden", "true");
        arrSp.append(tbIcon("arrow-right", 13));
        const nextSp = document.createElement("span");
        nextSp.textContent = formatRespMetricVal(m, m.post_avg, prof);
        vals.append(prevSp, arrSp, nextSp);

        const deltaEl = document.createElement("span");
        deltaEl.className = `tb-delta tb-delta-${m.small_sample ? "flat" : m.tone || "flat"} num`;
        deltaEl.textContent = formatRespDeltaText(m, prof);

        const nEl = document.createElement("span");
        nEl.className = "tiny muted num";
        nEl.textContent =
          m.key === "symptom_rate_wk"
            ? `${m.pre_count ?? 0} vs ${m.post_count ?? 0} logs${m.small_sample ? " · n<4 neutral" : ""}`
            : `n=${m.n_pre} vs ${m.n_post}${m.small_sample ? " · n<4 neutral" : ""}`;

        cell.append(lbl, vals, deltaEl, nEl);
        baGrid.append(cell);
      }
      sub.append(baGrid);
    } else {
      const noMet = document.createElement("p");
      noMet.className = "tiny muted";
      noMet.textContent = `No objective vitals or symptoms logged within ±${span} days of ${fmtShortMonthDay(activeStep.effective_on)}.`;
      sub.append(noMet);
    }

    if (Array.isArray(activeStep.labs_spanning) && activeStep.labs_spanning.length) {
      const labStrip = document.createElement("div");
      labStrip.className = "dr-labs-spanning num";
      const labLbl = document.createElement("span");
      labLbl.className = "ba-label";
      labLbl.textContent = "Spanning Lab Draws";
      labStrip.append(labLbl);
      for (const lb of activeStep.labs_spanning) {
        const chip = document.createElement("span");
        chip.className = "pill inline-arrow-seq";
        const sign = lb.delta > 0 ? "+" : "";
        chip.append(document.createTextNode(`${lb.biomarker}: `));
        appendArrowParts(chip, [
          `${lb.pre_text} (${fmtShortMonthDay(lb.pre_date)})`,
          `${lb.post_text} (${fmtShortMonthDay(lb.post_date)})${lb.delta != null ? ` · ${sign}${lb.delta}${lb.unit ? ` ${lb.unit}` : ""}` : ""}`,
        ]);
        labStrip.append(chip);
      }
      sub.append(labStrip);
    }

    box.append(sub);
  }

  // 2. Dose-Era Comparison Matrix (reuses toolbox-core .tb-compare-matrix)
  const eras = Array.isArray(resp.dose_eras) ? resp.dose_eras : [];
  const eraCols = Array.isArray(resp.era_columns) ? resp.era_columns : [];
  if (eras.length && eraCols.length) {
    const sub = document.createElement("div");
    sub.className = "dr-subcard";
    const head = document.createElement("div");
    head.className = "row-between";
    const h4 = document.createElement("h4");
    h4.className = "dr-heading";
    h4.textContent = "Dose-Era Comparison Matrix";
    const subTxt = document.createElement("span");
    subTxt.className = "tiny muted";
    subTxt.textContent = "Grouped from logged doses & dose history";
    head.append(h4, subTxt);

    const wrap = document.createElement("div");
    wrap.className = "tb-compare-matrix era-matrix-wrap";
    wrap.setAttribute("tabindex", "0");
    wrap.setAttribute("role", "region");
    wrap.setAttribute("aria-label", `Dose-era objective metrics for ${med.name}`);

    const tbl = document.createElement("table");
    tbl.className = "era-matrix";
    const thead = document.createElement("thead");
    const htr = document.createElement("tr");
    for (const colLbl of ["Dose Era", "Window", ...eraCols.map((c) => c.label)]) {
      const th = document.createElement("th");
      th.scope = "col";
      th.textContent = colLbl;
      htr.append(th);
    }
    thead.append(htr);

    const tbody = document.createElement("tbody");
    for (const era of eras) {
      const tr = document.createElement("tr");
      if (era.is_current) {
        tr.className = "is-current";
        tr.dataset.leader = "true";
      }
      const th = document.createElement("th");
      th.scope = "row";
      th.textContent = era.label;
      tr.append(th);

      const tdWin = document.createElement("td");
      tdWin.className = "num muted";
      tdWin.dataset.label = "Window";
      tdWin.textContent =
        era.key === "__pre__"
          ? `${era.days_count}d baseline`
          : `${fmtShortMonthDay(era.start_date)}–${fmtShortMonthDay(era.end_date)} (${era.days_count}d)`;
      tr.append(tdWin);

      for (const col of eraCols) {
        const td = document.createElement("td");
        td.className = "num";
        td.dataset.label = col.label;
        td.textContent = formatEraCellVal(col.key, era, prof);
        tr.append(td);
      }
      tbody.append(tr);
    }
    tbl.append(thead, tbody);
    wrap.append(tbl);
    sub.append(head, wrap);
    box.append(sub);
  }

  // 3. Objective Post-Dose Timing Profile (auto-hidden when <4 paired observations)
  const timing = resp.post_dose_timing;
  if (timing?.visible) {
    const sub = document.createElement("div");
    sub.className = "dr-subcard";
    const head = document.createElement("div");
    head.className = "row-between";
    const titleWrap = document.createElement("div");
    const h4 = document.createElement("h4");
    h4.className = "dr-heading";
    const isBed = timing.mode === "bedtime_sleep";
    h4.textContent = isBed
      ? "Bedtime Dosing Window vs. Next-Morning Sleep Recovery"
      : `Post-Dose BP, Pulse & Symptom Profile (${med.name}${med.dose ? ` ${med.dose}` : ""})`;
    const subTxt = document.createElement("div");
    subTxt.className = "tiny muted num";
    subTxt.textContent = isBed
      ? `Pairs bedtime dose clock window (+1d lag) with Sleep, Awakenings & HRV (n=${timing.total_pairs} nights)`
      : `Pairs logged dose time${timing.avg_taken_time ? ` (avg ${formatClockTime(timing.avg_taken_time)})` : ""} with timestamped BP/Pulse & symptoms (n=${timing.total_pairs} pairs)`;
    titleWrap.append(h4, subTxt);

    const badge = document.createElement("span");
    badge.className = "pill pill-accent inline-arrow-seq";
    if (isBed) {
      appendArrowParts(badge, ["Bedtime Timing", "Next-AM Sleep"]);
    } else {
      badge.textContent = "Daytime BP + Symptom Windows";
    }
    head.append(titleWrap, badge);

    const chartHost = document.createElement("div");
    renderPostDoseObjectiveChart(chartHost, timing, {
      activeBucket: entry.activeBucket ?? 0,
      onSelectBucket: (idx) => {
        entry.activeBucket = idx;
      },
    });
    sub.append(head, chartHost);
    box.append(sub);
  }

  return box;
}

export function openMedDoseResponse(medId, preferredStepDate = "") {
  const cleanId = String(medId || "").trim();
  if (!cleanId) return;
  const target = state.meds.find((m) => m.id === cleanId);
  if (target) {
    state.medsFilter = target.active ? "all" : "stopped";
  }
  state.expandedResponseMedId = cleanId;
  appHooks.switchTab("meds", { syncHash: true, replaceHash: false });
  renderMedsLabsProfile(currentProfile());
  loadMedResponse(cleanId, { preferredStepDate }).catch(() => {});
  window.requestAnimationFrame(() => {
    const card = document.querySelector(`[data-med-id="${CSS.escape(cleanId)}"]`);
    if (card instanceof HTMLElement) {
      scrollIntoViewSafe(card, { block: "start" });
    }
  });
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

  // Update 3-tile Regimen Summary strip & filter chip counts
  const activeMedsAll = visibleMeds.filter((m) => m.active);
  renderRegimenSummaryStrip(activeMedsAll, trialsByRegimen);

  const anyLogDates = new Set();
  for (const e of state.entries || []) {
    if (e.local_date) anyLogDates.add(String(e.local_date).slice(0, 10));
  }
  for (const v of state.vitals || []) {
    if (v.local_date) anyLogDates.add(String(v.local_date).slice(0, 10));
  }
  for (const ev of state.medEvents || []) {
    if (ev.local_date) anyLogDates.add(String(ev.local_date).slice(0, 10));
  }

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
    card.dataset.medId = m.id;

    const top = document.createElement("div");
    top.className = "row-between med-card-top";

    const left = document.createElement("div");
    left.className = "row-inline med-head-left";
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
    slotBadge.className = "pill med-slot-pill-desktop";
    slotBadge.textContent = `${kindLabel} · ${schedLabel}`;
    left.append(slotBadge);

    if (m.active) {
      const adh = computeMedAdherence30d(m, state.medEvents);
      const adhPill = document.createElement("span");
      adhPill.className = `pill med-adherence-badge num${adh.cls ? ` ${adh.cls}` : ""}`;
      const pctMatch = adh.text.match(/\((\d+%)\)/);
      const fullAdh = document.createElement("span");
      fullAdh.className = "label-full";
      fullAdh.textContent = adh.text;
      const shortAdh = document.createElement("span");
      shortAdh.className = "label-short";
      shortAdh.textContent = pctMatch ? pctMatch[1] : adh.text.replace(/^30d:\s*/, "");
      adhPill.append(fullAdh, shortAdh);
      left.append(adhPill);
    } else {
      const stoppedPill = document.createElement("span");
      stoppedPill.className = "pill med-adherence-badge";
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

    const handleTrialToggle = () => {
      state.medInlineForm = isFormTrial ? { id: null, kind: null, trialId: null } : { id: m.id, kind: "trial", trialId: null };
      renderMedsLabsProfile(currentProfile());
    };
    const handleEditMed = () => openEditMedDialog(m);
    const handleToggleActive = async () => {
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
    };
    const handleDeleteMed = () => {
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
    };

    const canTrackTrial = m.active && (!linkedTrial || linkedTrial.status === "archived");

    const actions = document.createElement("div");
    actions.className = "row-inline med-card-actions";
    const isRespOpen = state.expandedResponseMedId === m.id;
    const respBtn = document.createElement("button");
    respBtn.type = "button";
    respBtn.className = `btn btn-sm med-primary-btn${isRespOpen ? " btn-secondary" : ""}`;
    respBtn.setAttribute("aria-expanded", String(isRespOpen));
    const respSpan = document.createElement("span");
    respSpan.textContent = isRespOpen ? "Hide Response" : "Dose Response";
    respBtn.append(respSpan);
    respBtn.addEventListener("click", () => {
      if (isRespOpen) {
        state.expandedResponseMedId = "";
        renderMedsLabsProfile(currentProfile());
      } else {
        state.expandedResponseMedId = m.id;
        renderMedsLabsProfile(currentProfile());
        loadMedResponse(m.id).catch(() => {});
      }
    });
    actions.append(respBtn);

    if (m.active) {
      const doseBtn = document.createElement("button");
      doseBtn.type = "button";
      doseBtn.className = "btn btn-sm med-primary-btn";
      const dFull = document.createElement("span");
      dFull.className = "label-full";
      dFull.textContent = isFormDose ? "Close" : "Log Dose Change";
      const dShort = document.createElement("span");
      dShort.className = "label-short";
      dShort.textContent = isFormDose ? "Close" : "Log Dose";
      doseBtn.append(dFull, dShort);
      doseBtn.addEventListener("click", () => {
        state.medInlineForm = isFormDose ? { id: null, kind: null, trialId: null } : { id: m.id, kind: "dose", trialId: null };
        renderMedsLabsProfile(currentProfile());
      });
      actions.append(doseBtn);
    }

    // Desktop inline secondary actions
    const desktopSec = document.createElement("div");
    desktopSec.className = "row-inline med-secondary-inline";
    if (canTrackTrial) {
      const trialBtn = document.createElement("button");
      trialBtn.type = "button";
      trialBtn.className = "btn btn-ghost btn-sm";
      trialBtn.textContent = isFormTrial ? "Cancel" : "Track as Trial";
      trialBtn.addEventListener("click", handleTrialToggle);
      desktopSec.append(trialBtn);
    }
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", handleEditMed);

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "btn btn-ghost btn-sm";
    toggleBtn.textContent = m.active ? "Stop" : "Reactivate";
    toggleBtn.addEventListener("click", handleToggleActive);

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-ghost btn-sm text-danger";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", handleDeleteMed);
    desktopSec.append(editBtn, toggleBtn, delBtn);
    actions.append(desktopSec);

    // Mobile 44x44 overflow menu consolidating secondary actions
    const overflowDetails = document.createElement("details");
    overflowDetails.className = "med-overflow-menu";
    const overflowSummary = document.createElement("summary");
    overflowSummary.className = "btn btn-secondary btn-icon med-overflow-trigger";
    overflowSummary.setAttribute("aria-label", `More actions for ${m.name}`);
    overflowSummary.append(tbIcon("more"));
    const overflowPopover = document.createElement("div");
    overflowPopover.className = "med-overflow-popover";

    const addOverflowItem = (label, iconName, onClick, { danger = false } = {}) => {
      const itemBtn = document.createElement("button");
      itemBtn.type = "button";
      itemBtn.className = `btn btn-ghost btn-sm med-overflow-item${danger ? " text-danger" : ""}`;
      const lbl = document.createElement("span");
      lbl.textContent = label;
      itemBtn.append(tbIcon(iconName, "sm"), lbl);
      itemBtn.addEventListener("click", () => {
        overflowDetails.removeAttribute("open");
        onClick();
      });
      overflowPopover.append(itemBtn);
    };

    if (canTrackTrial) {
      addOverflowItem(isFormTrial ? "Cancel Trial Form" : "Track as Trial", "flask", handleTrialToggle);
    }
    addOverflowItem("Edit", "edit", handleEditMed);
    addOverflowItem(m.active ? "Stop" : "Reactivate", m.active ? "close" : "check", handleToggleActive);
    addOverflowItem("Delete", "trash", handleDeleteMed, { danger: true });
    overflowDetails.append(overflowSummary, overflowPopover);
    actions.append(overflowDetails);

    top.append(left, actions);
    card.append(top);

    // Compact mobile metadata subtitle (Supplement · Bedtime · Intended effect)
    const metaSubBits = [kindLabel, schedLabel, (m.intended_effect || "").trim()].filter(Boolean);
    const metaLine = document.createElement("div");
    metaLine.className = "muted med-meta-line-mobile";
    metaLine.textContent = metaSubBits.join(" · ");
    card.append(metaLine);

    // Intended effect & dosing notes (desktop)
    if ((m.intended_effect || "").trim()) {
      const intentEl = document.createElement("div");
      intentEl.className = "intent-strip med-intent-desktop";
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

    // HEALTH-1: 30-Day MAR Adherence Barcode on every active regimen card
    if (m.active) {
      card.append(buildMarBarcode(m, state.medEvents, anyLogDates));
    }

    // Append-only Dose History strip (with inline remove for mistyped titration steps when >1 step)
    const steps =
      Array.isArray(m.dose_history) && m.dose_history.length
        ? m.dose_history
        : m.started_on
          ? [{ effective_on: m.started_on, dose: m.dose || "Active", change_reason: m.change_note || "" }]
          : [];
    if (steps.length) {
      const hist = document.createElement("div");
      hist.className = "dose-history num";
      const canRemoveSteps = steps.length > 1;
      steps.forEach((step, idx) => {
        if (idx > 0) {
          const arr = document.createElement("span");
          arr.className = "dose-arrow";
          arr.setAttribute("aria-hidden", "true");
          arr.append(tbIcon("arrow-right", "sm"));
          hist.append(arr);
        }
        const canRemoveThis = canRemoveSteps && Boolean(step.id);
        const stepLabel = `${fmtShortMonthDay(step.effective_on)}: ${step.dose || "Started"}`;
        const stEl = document.createElement("span");
        stEl.className = `dose-step${idx === steps.length - 1 ? " is-current" : ""}${canRemoveThis ? " has-remove" : ""}`;
        const stTxt = document.createElement("span");
        stTxt.className = "dose-step-text";
        stTxt.textContent = stepLabel;
        stEl.append(stTxt);
        if (canRemoveThis) {
          const rmBtn = document.createElement("button");
          rmBtn.type = "button";
          rmBtn.className = "btn-chip-close btn-icon-danger dose-step-remove";
          rmBtn.setAttribute("aria-label", `Remove dose step ${stepLabel} for ${m.name}`);
          rmBtn.title = "Remove mistyped dose step";
          rmBtn.append(makeUiIcon("close", "ui-icon-sm"));
          rmBtn.addEventListener("click", async () => {
            const isLatest = idx === steps.length - 1;
            const fallbackStep = isLatest ? steps[steps.length - 2] : null;
            const rollbackHint = fallbackStep
              ? ` Current dose will revert to ${fallbackStep.dose || "previous dose"} (${fmtShortMonthDay(fallbackStep.effective_on)}).`
              : "";
            const confirmed = await confirmAction({
              title: "Remove titration step?",
              body: `Remove "${stepLabel}" from ${m.name}'s dose history?${rollbackHint}`,
              confirmLabel: "Remove Step",
              cancelLabel: "Cancel",
              danger: true,
            });
            if (!confirmed) return;
            rmBtn.disabled = true;
            try {
              await apiJson(
                `/api/meds/${encodeURIComponent(m.id)}/dose-history/${encodeURIComponent(step.id)}`,
                { method: "DELETE" },
              );
              showToast(`Removed dose step (${stepLabel})`, { tone: "info" });
              await loadAllData();
            } catch (err) {
              rmBtn.disabled = false;
              showToast(`Could not remove dose step: ${err.message}`, { tone: "danger" });
            }
          });
          stEl.append(rmBtn);
        }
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
        state.medInlineForm = { id: null, kind: null, trialId: null };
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
          state.medInlineForm = { id: null, kind: null, trialId: null };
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
        state.medInlineForm = { id: null, kind: null, trialId: null };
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
          state.medInlineForm = { id: null, kind: null, trialId: null };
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
        k1.className = "effect-k inline-arrow-seq";
        appendArrowParts(k1, ["Pre", `Post · ${lo.biomarker}`]);
        const v1 = document.createElement("span");
        v1.className = "effect-v num inline-arrow-seq";
        const preTxt = lo.pre_draw
          ? `${lo.pre_draw.value_text}${lo.unit ? ` ${lo.unit}` : ""} (${fmtShortMonthDay(lo.pre_draw.test_date)})`
          : "No pre-start draw";
        const postTxt = lo.post_draw
          ? `${lo.post_draw.value_text}${lo.unit ? ` ${lo.unit}` : ""} (${fmtShortMonthDay(lo.post_draw.test_date)})`
          : "Awaiting follow-up";
        appendArrowParts(v1, [preTxt, postTxt]);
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
        v1.className = "effect-v num inline-arrow-seq";
        const bTxt =
          linkedTrial.baseline_avg != null
            ? `${formatTrialMetricVal(linkedTrial.baseline_avg, linkedTrial.metric_unit)} (n=${linkedTrial.baseline_n})`
            : "Gathering baseline";
        const dTxt =
          linkedTrial.during_avg != null
            ? `${formatTrialMetricVal(linkedTrial.during_avg, linkedTrial.metric_unit)} (n=${linkedTrial.during_n})`
            : "Gathering data";
        appendArrowParts(v1, [bTxt, dTxt]);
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
        s2.className = "effect-sub num";
        if (linkedTrial.signal_confidence && linkedTrial.signal_confidence !== "insufficient") {
          const tPart = linkedTrial.welch_t != null ? ` · Welch t=${linkedTrial.welch_t}` : "";
          s2.textContent = `${formatStatusLabel(linkedTrial.signal_confidence)} signal${tPart}`;
        } else if (linkedTrial.during_n < 5) {
          s2.textContent = "Need n≥5 trial days for verdict";
        } else {
          const tPart = linkedTrial.welch_t != null ? ` · Welch t=${linkedTrial.welch_t}` : "";
          s2.textContent = `Pre-start baseline vs. active phase${tPart}`;
        }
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
      card.append(buildTrialLifecycleSection(linkedTrial, m));
    }

    if (isRespOpen) {
      card.append(buildDoseResponseWorkbench(m, prof));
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
  const viewMode = state.doctorViewMode === "text" ? "text" : "visual";
  const modeBar = $("doctor-view-mode");
  if (modeBar) {
    for (const b of modeBar.querySelectorAll("button[data-doctor-mode]")) {
      b.setAttribute("aria-pressed", String(b.dataset.doctorMode === viewMode));
    }
  }
  if (!doc) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Loading clinician brief…";
    host.append(p);
    return;
  }

  const prof = doc.profile || currentProfile();
  const abnCnt = Number(doc.labs_abnormal_count || 0);
  const totCnt = Number(doc.labs_total_count || 0);
  for (const labsSel of [$("doctor-labs-select"), $("doctor-labs-mobile-select")]) {
    if (!labsSel) continue;
    labsSel.value = doc.labs_mode || state.doctorLabsMode || "none";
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
  hStrong.textContent =
    viewMode === "visual"
      ? `Clinical Flowsheet & Visit Brief · Last ${doc.days} Days`
      : `Health Summary · Last ${doc.days} Days`;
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

  // 1b. HEALTH-3: Synchronized Powsner-Tufte Visual Clinical Flowsheet SVG (desktop & print)
  if (viewMode === "visual" && doc.flowsheet) {
    const flowWrap = document.createElement("div");
    flowWrap.className = "doctor-flowsheet-wrap tb-print-keep";
    renderDoctorFlowsheetSvg(flowWrap, doc.flowsheet, {
      profile: prof,
      scrubDate: state.doctorScrubDate,
      onScrub: (ds) => {
        state.doctorScrubDate = ds;
      },
    });
    host.append(flowWrap);
  }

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

  // 3. 2-Column Print-Safe Folio: Visit Questions (with pen checkboxes) + Regimen Changes & Trial Verdicts
  const folio = document.createElement("div");
  folio.className = "doctor-folio-cols tb-print-cols-2";

  const questions = doc.doctor_questions || [];
  const qSec = makeSection("Questions for This Visit");
  if (questions.length) {
    const ul = document.createElement("ul");
    ul.className = "doctor-q-list";
    questions.forEach((q, qIdx) => {
      const li = document.createElement("li");
      li.className = "doctor-q-item";
      const lbl = document.createElement("label");
      lbl.className = "doctor-q-label";
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.className = "doctor-q-check";
      chk.id = `doctor-q-chk-${qIdx}`;
      chk.checked = state.checkedDoctorQuestions.has(q);
      disableAutofill(chk);
      chk.addEventListener("change", () => {
        if (chk.checked) state.checkedDoctorQuestions.add(q);
        else state.checkedDoctorQuestions.delete(q);
      });
      const box = document.createElement("span");
      box.className = "doctor-q-box";
      box.setAttribute("aria-hidden", "true");
      box.append(tbIcon("check", "sm"));
      const txt = document.createElement("span");
      txt.className = "doctor-q-text";
      txt.textContent = q;
      lbl.append(chk, box, txt);
      li.append(lbl);
      ul.append(li);
    });
    qSec.append(ul);
  } else {
    const emptyQ = document.createElement("p");
    emptyQ.className = "muted tiny";
    emptyQ.textContent = "None queued yet — add questions in Profile or via the AI Advisor.";
    qSec.append(emptyQ);
  }

  const changes = doc.recent_changes || [];
  const habits = doc.playbook_interventions || [];
  const exps = doc.active_experiments || [];
  const chgSec = makeSection("Regimen Changes & Trial Verdicts");
  if (changes.length || habits.length || exps.length) {
    const ul = document.createElement("ul");
    ul.className = "doctor-changes-list num";
    for (const ch of changes.slice(0, 8)) {
      const li = document.createElement("li");
      li.className = "doctor-change-row";
      const dtSpan = document.createElement("span");
      dtSpan.className = "doctor-change-date";
      dtSpan.textContent = ch.date ? fmtShortMonthDay(ch.date) : "";
      const txtWrap = document.createElement("span");
      const titleStrong = document.createElement("strong");
      titleStrong.textContent = ch.title || "";
      txtWrap.append(titleStrong, document.createTextNode(ch.detail ? ` — ${ch.detail}` : ""));
      li.append(dtSpan, txtWrap);
      ul.append(li);
    }
    for (const h of habits) {
      const li = document.createElement("li");
      li.className = "doctor-change-row";
      const dtSpan = document.createElement("span");
      dtSpan.className = "doctor-change-date";
      dtSpan.textContent = "Proven";
      const txtWrap = document.createElement("span");
      const strong = document.createElement("strong");
      strong.textContent = h.title;
      txtWrap.append(
        strong,
        document.createTextNode(`${h.effect ? ` — ${h.effect}` : ""} (30d: ${h.adherence_30d})`),
      );
      li.append(dtSpan, txtWrap);
      ul.append(li);
    }
    for (const e of exps) {
      const li = document.createElement("li");
      li.className = "doctor-change-row";
      const dtSpan = document.createElement("span");
      dtSpan.className = "doctor-change-date";
      dtSpan.textContent = "Trial";
      const txtWrap = document.createElement("span");
      const strong = document.createElement("strong");
      strong.textContent = e.title;
      const deltaTxt =
        e.delta != null
          ? ` · ${e.delta > 0 ? "+" : ""}${e.delta} ${e.unit || ""} ${e.metric_label || ""}`.trimEnd()
          : "";
      txtWrap.append(strong, document.createTextNode(` (since ${fmtShortMonthDay(e.start_date)}${deltaTxt})`));
      li.append(dtSpan, txtWrap);
      ul.append(li);
    }
    chgSec.append(ul);
  } else {
    const emptyChg = document.createElement("p");
    emptyChg.className = "muted tiny";
    emptyChg.textContent = "No regimen changes or trials recorded in this window.";
    chgSec.append(emptyChg);
  }

  folio.append(qSec, chgSec);
  host.append(folio);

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

  // Calm mobile note pointing to desktop / Export PDF for the 580px multi-lane flowsheet
  if (viewMode === "visual" && doc.flowsheet) {
    const mobileNote = document.createElement("div");
    mobileNote.className = "doctor-mobile-flowsheet-note no-print";
    const noteTxt = document.createElement("span");
    noteTxt.textContent =
      "Full multi-lane Powsner–Tufte clinical flowsheet & 1-page printable sheet work best on desktop or via Export PDF.";
    mobileNote.append(tbIcon("info", "sm"), noteTxt);
    host.append(mobileNote);
  }
}
