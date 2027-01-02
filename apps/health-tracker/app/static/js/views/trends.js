/* Health Tracker — Trends Tab Charts, Flowsheet Band Strip, Correlations & Weekly Reviews */

import { renderMarkdown, tbIcon } from "toolbox-ui";
import { renderBarChart, renderLineChart, renderTimeOfDayChart, syncChartsScrubDate } from "../../charts.js";
import { openAdvisorWithPrompt } from "../advisor.js";
import { $ } from "../dom.js";
import { formatStatusLabel, formatTrackerValue, formatWeight, isMetric, lbToDisplay } from "../format.js";
import { LB_PER_KG, appHooks, state } from "../state.js";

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

function fmtShortDate(iso) {
  const s = String(iso || "").slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
  const [y, m, d] = s.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function getSelectedBand(dash) {
  const spans = dash?.timeline_spans || [];
  if (!state.selectedBandId) return null;
  return spans.find((b) => b.id === state.selectedBandId) || null;
}

function getActiveHighlightRange(dash) {
  const sel = getSelectedBand(dash);
  if (!sel || !sel.highlight_start || !sel.highlight_end) return null;
  return [sel.highlight_start, sel.highlight_end];
}

function computePhaseSummary(band, series, prof) {
  if (!band || !Array.isArray(series) || !series.length) return [];
  const start = band.highlight_start;
  const end = band.highlight_end;
  const preRows = series.filter((d) => d.date < start);
  const duringRows = series.filter((d) => d.date >= start && d.date <= end);

  const avgOf = (rows, key) => {
    const vals = rows.map((r) => r[key]).filter((v) => v !== null && v !== undefined && !Number.isNaN(Number(v)));
    if (!vals.length) return null;
    return { avg: vals.reduce((a, b) => a + Number(b), 0) / vals.length, n: vals.length };
  };

  const specs = [
    { key: "sleep_hours", label: "Sleep", unit: "h", digits: 1, good: "higher" },
    { key: "bp_systolic", label: "Systolic BP", unit: " mmHg", digits: 1, good: "lower" },
    { key: "awakenings", label: "Awakenings", unit: "/nt", digits: 1, good: "lower" },
    {
      key: "weight_lb",
      label: "Weight",
      unit: isMetric(prof) ? " kg" : " lb",
      digits: 1,
      good: "lower",
      transform: (v) => (isMetric(prof) ? v / LB_PER_KG : v),
    },
    { key: "active_min", label: "Active", unit: "m", digits: 0, good: "higher" },
  ];

  const metrics = [];
  for (const sp of specs) {
    const pre = avgOf(preRows, sp.key);
    const dur = avgOf(duringRows, sp.key);
    if (!dur) continue;
    const tx = sp.transform || ((v) => v);
    const durV = Number(tx(dur.avg).toFixed(sp.digits));
    if (pre) {
      const preV = Number(tx(pre.avg).toFixed(sp.digits));
      const diff = Number((durV - preV).toFixed(sp.digits));
      const favorable = diff === 0 ? null : sp.good === "higher" ? diff > 0 : diff < 0;
      metrics.push({
        label: sp.label,
        preText: `${preV}${sp.unit}`,
        durText: `${durV}${sp.unit}`,
        text: `${preV}${sp.unit} to ${durV}${sp.unit}`,
        deltaText: `${diff > 0 ? "+" : ""}${diff}${sp.unit}`,
        tone: favorable === true ? "pos" : favorable === false ? "neg" : "flat",
        nText: `n=${pre.n} vs ${dur.n}`,
      });
    } else {
      metrics.push({
        label: sp.label,
        text: `${durV}${sp.unit} avg`,
        deltaText: `n=${dur.n}`,
        tone: "flat",
        nText: "",
      });
    }
  }
  return metrics.slice(0, 3);
}

function updateBandScrubLines(dash, dateStr) {
  const host = $("flowsheet-band-rows");
  if (!host) return;
  const dates = (dash?.series || []).map((d) => d.date);
  const idx = dateStr ? dates.indexOf(dateStr) : -1;
  const pct = idx >= 0 && dates.length > 1 ? (idx / (dates.length - 1)) * 100 : -1;

  for (const track of host.querySelectorAll(".flowsheet-band-track")) {
    let line = /** @type {HTMLElement | null} */ (track.querySelector(".flowsheet-scrub-line"));
    if (pct < 0) {
      if (line) line.hidden = true;
      continue;
    }
    if (!line) {
      line = document.createElement("span");
      line.className = "flowsheet-scrub-line";
      line.setAttribute("aria-hidden", "true");
      track.append(line);
    }
    line.hidden = false;
    line.style.left = `${pct.toFixed(2)}%`;
  }
}

export function updateTrendsScrubStrip(dash, dateStr) {
  const strip = $("trends-scrub-strip");
  if (!strip) return;
  const series = dash?.series || [];
  const spans = dash?.timeline_spans || [];
  const cleanDate = String(dateStr || "").slice(0, 10);

  if (!cleanDate) {
    strip.dataset.scrubbing = "false";
    if (!spans.length) {
      strip.hidden = true;
      return;
    }
    strip.hidden = false;
    strip.replaceChildren();
    const hint = document.createElement("span");
    hint.className = "muted";
    hint.textContent = "Hover, tap, or use arrow keys on any chart day to inspect vitals and active stack together.";
    const winSpan = document.createElement("span");
    winSpan.className = "muted tiny";
    if (series.length) {
      winSpan.textContent = `${fmtShortDate(series[0].date)} – ${fmtShortDate(series[series.length - 1].date)}`;
    }
    strip.append(hint, winSpan);
    return;
  }

  const dayRec = series.find((d) => d.date === cleanDate);
  if (!dayRec) {
    strip.hidden = true;
    return;
  }
  const prof = dash?.profile || {};
  strip.dataset.scrubbing = "true";
  strip.hidden = false;
  strip.replaceChildren();

  const left = document.createElement("span");
  const dateStrong = document.createElement("strong");
  dateStrong.textContent = fmtShortDate(cleanDate);
  const vitalsBits = [];
  if (dayRec.sleep_hours != null) vitalsBits.push(`Sleep ${dayRec.sleep_hours}h`);
  if (dayRec.bp_systolic != null && dayRec.bp_diastolic != null) {
    vitalsBits.push(`BP ${Math.round(dayRec.bp_systolic)}/${Math.round(dayRec.bp_diastolic)}`);
  }
  if (dayRec.weight_lb != null) vitalsBits.push(formatWeight(dayRec.weight_lb, prof));
  if (dayRec.active_min > 0) vitalsBits.push(`${dayRec.active_min}m active`);
  for (const trk of (dash?.custom_trackers || []).filter((t) => t.active !== false).slice(0, 3)) {
    const tv = dayRec[`tracker_${trk.key}`];
    if (tv !== null && tv !== undefined) {
      vitalsBits.push(`${trk.label} ${formatTrackerValue(tv, trk)}`);
    }
  }
  left.append(
    dateStrong,
    document.createTextNode(vitalsBits.length ? ` · ${vitalsBits.join(" · ")}` : " · No vitals logged"),
  );

  const activeItems = [];
  for (const b of spans) {
    const seg = (b.segments || []).find((s) => cleanDate >= s.start_date && cleanDate <= s.end_date);
    if (!seg) continue;
    activeItems.push(seg.dose ? `${b.name} (${seg.dose})` : b.name);
  }
  const right = document.createElement("span");
  right.className = "muted tiny";
  right.textContent = activeItems.length ? `Active: ${activeItems.slice(0, 4).join(" · ")}` : "No active regimen bands";
  strip.append(left, right);
}

function handleChartScrub(dash, dateStr) {
  state.scrubDate = String(dateStr || "").slice(0, 10);
  syncChartsScrubDate(state.scrubDate);
  updateBandScrubLines(dash, state.scrubDate);
  updateTrendsScrubStrip(dash, state.scrubDate);
}

export function renderFlowsheetBandStrip(dash) {
  const card = $("trends-flowsheet-card");
  const rowsHost = $("flowsheet-band-rows");
  const chipsHost = $("flowsheet-phase-chips");
  const readoutEl = $("flowsheet-phase-readout");
  const clearBtn = $("flowsheet-clear-btn");
  const headingEl = $("flowsheet-heading");
  if (!card || !rowsHost) return;

  const series = dash?.series || [];
  const spans = (dash?.timeline_spans || []).filter((sp) => sp.kind === "med");
  if (!spans.length || !series.length) {
    card.hidden = true;
    return;
  }
  card.hidden = false;
  const winStart = series[0].date;
  const winEnd = series[series.length - 1].date;
  if (headingEl) {
    headingEl.textContent = `Active Regimen Bands (${fmtShortDate(winStart)} – ${fmtShortDate(winEnd)})`;
  }

  const visibleSpans = spans;

  if (state.selectedBandId && !visibleSpans.some((b) => b.id === state.selectedBandId)) {
    state.selectedBandId = "";
  }

  if (chipsHost) {
    chipsHost.replaceChildren();
    for (const sp of visibleSpans) {
      const isSel = sp.id === state.selectedBandId;
      const segs = sp.segments || [];
      const latestStep = [...segs].reverse().find((s) => s.is_step_change);
      const latestDose = latestStep?.dose || sp.dose || segs[segs.length - 1]?.dose || "";
      const shortName = String(sp.name || "")
        .replace(/^Magnesium\s+Glycinate$/i, "Mag")
        .replace(/^Vitamin\s+/i, "Vit ");
      const chipText = [
        [shortName, latestDose].filter(Boolean).join(" "),
        latestStep?.start_date ? fmtShortDate(latestStep.start_date) : "",
      ]
        .filter(Boolean)
        .join(" · ");

      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "tb-chip flowsheet-phase-chip";
      chip.setAttribute("aria-pressed", String(isSel));
      chip.title = `${sp.name}${latestDose ? ` (${latestDose})` : ""}`;
      const lbl = document.createElement("span");
      lbl.textContent = chipText || sp.name;
      chip.append(lbl);
      chip.addEventListener("click", () => {
        state.selectedBandId = isSel ? "" : sp.id;
        renderTrendsTab(dash);
      });
      chipsHost.append(chip);
    }
  }

  rowsHost.replaceChildren();
  const dates = series.map((d) => d.date);
  const totalSpan = Math.max(1, dates.length - 1);
  const pctForDate = (iso) => {
    const idx = dates.indexOf(iso);
    if (idx >= 0) return (idx / totalSpan) * 100;
    if (iso <= winStart) return 0;
    if (iso >= winEnd) return 100;
    const msStart = Date.parse(`${winStart}T00:00:00Z`);
    const msEnd = Date.parse(`${winEnd}T00:00:00Z`);
    const msCur = Date.parse(`${iso}T00:00:00Z`);
    if (!Number.isFinite(msStart) || !Number.isFinite(msEnd) || msEnd <= msStart) return 0;
    return Math.max(0, Math.min(100, ((msCur - msStart) / (msEnd - msStart)) * 100));
  };

  for (const sp of visibleSpans) {
    const isSel = sp.id === state.selectedBandId;
    const row = document.createElement("div");
    row.className = "flowsheet-band-row";
    row.dataset.selected = String(isSel);

    const metaBtn = document.createElement("button");
    metaBtn.type = "button";
    metaBtn.className = "flowsheet-band-meta";
    metaBtn.setAttribute("aria-pressed", String(isSel));
    metaBtn.addEventListener("click", () => {
      state.selectedBandId = isSel ? "" : sp.id;
      renderTrendsTab(dash);
    });
    const nameEl = document.createElement("span");
    nameEl.className = "flowsheet-band-name";
    nameEl.textContent = sp.name;
    const subEl = document.createElement("span");
    subEl.className = "flowsheet-band-sub num";
    const segs = sp.segments || [];
    const originPrefix = sp.started_before_window ? `Since ${fmtShortDate(sp.started_on)}` : `Started ${fmtShortDate(sp.started_on)}`;
    if (segs.length > 1) {
      const doses = segs.map((s) => s.dose).filter(Boolean);
      subEl.append(document.createTextNode(doses.length ? `${originPrefix} · ` : originPrefix));
      appendArrowParts(subEl, doses);
    } else {
      const doseTrail = sp.dose || "";
      subEl.textContent = doseTrail ? `${originPrefix} · ${doseTrail}` : originPrefix;
    }
    metaBtn.append(nameEl, subEl);

    const track = document.createElement("div");
    track.className = "flowsheet-band-track";
    for (const seg of segs) {
      const leftPct = pctForDate(seg.start_date);
      const rightPct = pctForDate(seg.end_date);
      const widthPct = Math.max(4, rightPct - leftPct);
      const isStepBtn = Boolean(seg.is_step_change && sp.source_id);
      const segEl = document.createElement("button");
      segEl.type = "button";
      const kindCls = seg.is_step_change ? "kind-med-step" : "kind-med";
      segEl.className = `flowsheet-band-span ${kindCls}${seg.started_before_window ? " is-continued-left" : ""}`;
      segEl.style.left = `${leftPct.toFixed(2)}%`;
      segEl.style.width = `${Math.min(100 - leftPct, widthPct).toFixed(2)}%`;
      segEl.textContent = seg.is_step_change
        ? `${seg.label} (${fmtShortDate(seg.start_date)})`
        : seg.label;
      if (isStepBtn) {
        segEl.title = `Inspect ${sp.name} ${seg.label} dose response on Meds tab`;
        segEl.setAttribute("aria-label", `Inspect ${sp.name} ${seg.label} dose response on Meds tab`);
        segEl.addEventListener("click", () => {
          appHooks.openMedDoseResponse?.(sp.source_id, seg.start_date);
        });
      } else {
        segEl.setAttribute("aria-pressed", String(isSel));
        segEl.addEventListener("click", () => {
          state.selectedBandId = isSel ? "" : sp.id;
          renderTrendsTab(dash);
        });
      }
      track.append(segEl);
    }

    row.append(metaBtn, track);
    rowsHost.append(row);
  }

  const selBand = getSelectedBand(dash);
  if (clearBtn) clearBtn.hidden = !selBand;
  if (readoutEl) {
    if (!selBand) {
      readoutEl.hidden = true;
    } else {
      readoutEl.hidden = false;
      readoutEl.replaceChildren();
      const headSpan = document.createElement("span");
      const titleStrong = document.createElement("strong");
      titleStrong.textContent = `${selBand.name}`;
      headSpan.append(
        titleStrong,
        document.createTextNode(
          ` (${fmtShortDate(selBand.highlight_start)} – ${fmtShortDate(selBand.highlight_end)}):`,
        ),
      );
      readoutEl.append(headSpan);

      const metrics = computePhaseSummary(selBand, series, dash.profile || {});
      if (metrics.length) {
        const chipsWrap = document.createElement("div");
        chipsWrap.className = "row-inline flowsheet-phase-metrics";
        for (const m of metrics) {
          const item = document.createElement("span");
          item.className = "flowsheet-phase-item";
          const lbl = document.createElement("span");
          lbl.className = "inline-arrow-seq";
          if (m.preText && m.durText) {
            lbl.append(document.createTextNode(`${m.label} ${m.preText}`), makeInlineArrow(), document.createTextNode(`${m.durText} `));
          } else {
            lbl.textContent = `${m.label} ${m.text} `;
          }
          const delta = document.createElement("span");
          delta.className = `tb-delta tb-delta-${m.tone} num`;
          delta.textContent = m.deltaText;
          item.append(lbl, delta);
          if (m.nText) {
            const nEl = document.createElement("span");
            nEl.className = "muted tiny";
            nEl.textContent = ` (${m.nText})`;
            item.append(nEl);
          }
          chipsWrap.append(item);
        }
        readoutEl.append(chipsWrap);
      } else {
        const noData = document.createElement("span");
        noData.className = "muted";
        noData.textContent = "Phase shaded across charts below.";
        readoutEl.append(noData);
      }

      if (selBand.kind === "med" && selBand.source_id) {
        const jumpBtn = document.createElement("button");
        jumpBtn.type = "button";
        jumpBtn.className = "btn btn-secondary btn-sm";
        const jLbl = document.createElement("span");
        jLbl.textContent = "Dose Response";
        jumpBtn.append(jLbl, tbIcon("arrow-right", "sm"));
        jumpBtn.addEventListener("click", () => {
          appHooks.openMedDoseResponse?.(selBand.source_id, selBand.highlight_start);
        });
        readoutEl.append(jumpBtn);
      }
    }
  }

  updateBandScrubLines(dash, state.scrubDate);
  updateTrendsScrubStrip(dash, state.scrubDate);
}

export function renderBpChart(dash) {
  const series = dash?.series || [];
  const markers = dash?.markers || [];
  const prof = dash?.profile || {};
  const mode = state.bpChartMode || "all";
  const highlightRange = getActiveHighlightRange(dash);

  let lines;
  let emptyText = "Not enough blood pressure readings yet.";
  if (mode === "am") {
    lines = [
      { key: "bp_sys_am", label: "Systolic (AM)", color: "var(--danger)", width: 2.2 },
      { key: "bp_dia_am", label: "Diastolic (AM)", color: "var(--accent)", width: 2.0 },
    ];
    emptyText = "No morning (AM) blood pressure readings in this timeframe.";
  } else if (mode === "pm") {
    lines = [
      { key: "bp_sys_pm", label: "Systolic (PM)", color: "var(--danger)", width: 2.2 },
      { key: "bp_dia_pm", label: "Diastolic (PM)", color: "var(--accent)", width: 2.0 },
    ];
    emptyText = "No afternoon or evening (PM) BP readings in this window.";
  } else {
    lines = [
      { key: "bp_systolic", label: "Systolic", color: "var(--danger)", width: 2.2 },
      { key: "bp_diastolic", label: "Diastolic", color: "var(--accent)", width: 2.0 },
    ];
  }

  renderLineChart($("chart-bp"), series, {
    ariaLabel: `Blood pressure trend (${mode.toUpperCase()})`,
    unit: "mmHg",
    targetLine: prof.target_bp_sys || 120,
    markers,
    highlightRange,
    scrubDate: state.scrubDate,
    onScrub: (ds) => handleChartScrub(dash, ds),
    emptyText,
    lines,
  });
}

export function renderSleepChart(dash) {
  const series = dash?.series || [];
  const markers = dash?.markers || [];
  const prof = dash?.profile || {};
  const mode = state.sleepChartMode || "duration";
  const titleEl = $("chart-sleep-title");
  const legendEl = $("chart-sleep-legend");
  const highlightRange = getActiveHighlightRange(dash);

  if (mode === "recovery") {
    if (titleEl) titleEl.textContent = "Sleep Quality & Recovery";
    if (legendEl) {
      legendEl.replaceChildren();
      const leftGroup = document.createElement("span");
      leftGroup.className = "chart-legend-group";
      const leftPrefix = document.createElement("span");
      leftPrefix.textContent = "Left:";
      leftGroup.append(leftPrefix);
      for (const [dotCls, txt] of [
        ["dot-danger", "RHR (bpm)"],
        ["dot-accent", "HRV (ms)"],
      ]) {
        const item = document.createElement("span");
        item.className = "chart-legend-item";
        const dot = document.createElement("span");
        dot.className = `dot ${dotCls}`;
        item.append(dot, document.createTextNode(txt));
        leftGroup.append(item);
      }
      const rightGroup = document.createElement("span");
      rightGroup.className = "chart-legend-group";
      const rightPrefix = document.createElement("span");
      rightPrefix.textContent = "Right:";
      const rightItem = document.createElement("span");
      rightItem.className = "chart-legend-item";
      const qDot = document.createElement("span");
      qDot.className = "dot dot-purple";
      rightItem.append(qDot, document.createTextNode("Quality (/5)"));
      rightGroup.append(rightPrefix, rightItem);
      legendEl.append(leftGroup, rightGroup);
    }
    renderLineChart($("chart-sleep"), series, {
      ariaLabel: "Sleep quality, resting heart rate, and HRV trend",
      unit: "",
      leftAxisLabel: "RHR (bpm) · HRV (ms)",
      rightAxisLabel: "Quality (/5)",
      rightYMin: 1,
      rightYMax: 5,
      markers,
      highlightRange,
      scrubDate: state.scrubDate,
      onScrub: (ds) => handleChartScrub(dash, ds),
      emptyText: "Log sleep quality, resting HR, or HRV to see recovery trends.",
      lines: [
        {
          key: "sleep_quality",
          label: "Quality",
          color: "var(--purple)",
          axis: "right",
          unit: "/5",
          style: "bar",
          fillOpacity: 0.22,
        },
        {
          key: "resting_hr",
          label: "Resting HR",
          color: "var(--danger)",
          width: 2.0,
          dashed: true,
          pointRadius: 2.7,
          unit: "bpm",
        },
        {
          key: "hrv_ms",
          label: "HRV",
          color: "var(--accent)",
          width: 2.2,
          pointRadius: 2.7,
          unit: "ms",
        },
      ],
    });
    return;
  }

  if (titleEl) titleEl.textContent = "Sleep Duration (hrs)";
  if (legendEl) {
    legendEl.replaceChildren();
    const dot = document.createElement("span");
    dot.className = "dot dot-purple";
    legendEl.append(dot, document.createTextNode("Hours"));
  }
  renderLineChart($("chart-sleep"), series, {
    ariaLabel: "Sleep duration trend",
    unit: "hrs",
    targetLine: prof.target_sleep_hours || 7.5,
    markers,
    highlightRange,
    scrubDate: state.scrubDate,
    onScrub: (ds) => handleChartScrub(dash, ds),
    lines: [{ key: "sleep_hours", label: "Sleep", color: "var(--purple)", width: 2.2 }],
  });
}

export function renderTrendsTab(dash) {
  const corrsEl = $("correlations-grid");
  corrsEl.replaceChildren();
  const corrs = dash.correlations || [];
  const sigLbl = $("trends-signals-label");
  if (sigLbl) {
    sigLbl.textContent = corrs.length ? `Signals (${corrs.length})` : "Signals";
  }
  if (!corrs.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent =
      "Requires at least 4 observations per group across varied days.";
    corrsEl.append(p);
  } else {
    const habitsApp = (state.suite?.suite_apps || []).find(
      (a) => a && a.key === "habits" && typeof a.url === "string" && /^https?:\/\//i.test(a.url.trim()),
    );
    for (const c of corrs) {
      const card = document.createElement("div");
      card.className = "corr-card";
      const top = document.createElement("div");
      top.className = "row-between";
      const title = document.createElement("strong");
      title.className = "corr-title";
      appendArrowParts(title, [String(c.factor || ""), String(c.outcome_label || "")]);
      const pill = document.createElement("span");
      pill.className = `pill num ${c.favorable ? "pill-ok" : "pill-warn"}`;
      const unitSep = String(c.unit || "").startsWith("/") ? "" : " ";
      pill.textContent = `${c.delta > 0 ? "+" : ""}${c.delta}${unitSep}${c.unit}`;
      top.append(title, pill);

      const desc = document.createElement("div");
      desc.className = "muted";
      desc.style.fontSize = "0.84rem";
      desc.textContent = c.summary;

      const foot = document.createElement("div");
      foot.className = "row-between";
      const conf = document.createElement("span");
      conf.className = "tag-chip";
      conf.textContent = `${formatStatusLabel(c.confidence)} Signal${c.lag_days ? ` · +${c.lag_days}d lag` : ""}`;

      const footActs = document.createElement("div");
      footActs.className = "row-inline";
      if (habitsApp) {
        const habitsLink = document.createElement("a");
        habitsLink.className = "btn btn-ghost btn-sm";
        habitsLink.href = habitsApp.url.trim();
        habitsLink.target = "_blank";
        habitsLink.rel = "noopener noreferrer";
        const hLbl = document.createElement("span");
        hLbl.textContent = "Test in Habits";
        habitsLink.append(hLbl, tbIcon("arrow-right", "sm"));
        footActs.append(habitsLink);
      }
      const askBtn = document.createElement("button");
      askBtn.type = "button";
      askBtn.className = "btn btn-ai btn-sm";
      const askLbl = document.createElement("span");
      askLbl.textContent = "Analyze";
      askBtn.append(tbIcon("robot"), askLbl);
      askBtn.addEventListener("click", () => {
        openAdvisorWithPrompt(
          `Dig deeper into this pattern in my data: "${c.factor} → ${c.outcome_label} (${c.summary})". Is it confounded by anything else?`,
        );
      });
      footActs.append(askBtn);
      foot.append(conf, footActs);
      card.append(top, desc, foot);
      corrsEl.append(card);
    }
  }

  renderFlowsheetBandStrip(dash);

  const series = dash.series || [];
  const markers = dash.markers || [];
  const prof = dash.profile || {};
  const highlightRange = getActiveHighlightRange(dash);
  const metricUnits = isMetric(prof);
  const weightSeries = metricUnits
    ? series.map((d) => ({
        ...d,
        weight_disp: d.weight_lb != null ? Number((d.weight_lb / LB_PER_KG).toFixed(1)) : null,
        weight_ma7_disp: d.weight_ma7 != null ? Number((d.weight_ma7 / LB_PER_KG).toFixed(1)) : null,
      }))
    : series.map((d) => ({
        ...d,
        weight_disp: d.weight_lb,
        weight_ma7_disp: d.weight_ma7,
      }));

  renderLineChart($("chart-weight"), weightSeries, {
    ariaLabel: "Weight trend",
    unit: metricUnits ? "kg" : "lb",
    targetLine: lbToDisplay(prof.target_weight_lb, prof),
    markers,
    highlightRange,
    scrubDate: state.scrubDate,
    onScrub: (ds) => handleChartScrub(dash, ds),
    lines: [
      { key: "weight_disp", label: "Daily Weight", color: "var(--accent)", width: 1.6, pointRadius: 3 },
      { key: "weight_ma7_disp", label: "7-Day MA", color: "var(--warm)", width: 2.5, hidePoints: true },
    ],
  });

  renderBpChart(dash);
  renderSleepChart(dash);

  renderBarChart($("chart-activity"), series, {
    ariaLabel: "Daily active minutes",
    key: "active_min",
    label: "Active min",
    unit: "min",
    targetLine: 30,
    color: "var(--ok)",
    markers,
    highlightRange,
    scrubDate: state.scrubDate,
    onScrub: (ds) => handleChartScrub(dash, ds),
  });

  renderCustomTrackerCharts(dash, series, markers, highlightRange);

  // Saved weekly reviews
  const revList = $("weekly-reviews-list");
  revList.replaceChildren();
  const reviews = state.reviews || [];
  revList.hidden = !reviews.length;
  for (const rev of reviews) {
    const box = document.createElement("details");
    box.className = "weekly-review-item";
    const sum = document.createElement("summary");
    sum.className = "strong";
    sum.style.cursor = "pointer";
    sum.textContent = `Weekly Review — week ending ${rev.week_end_date}`;
    const body = document.createElement("div");
    body.className = "md-body";
    body.style.marginTop = "0.55rem";
    renderMarkdown(body, rev.content);
    box.append(sum, body);
    revList.append(box);
  }
}

function renderCustomTrackerCharts(dash, series, markers, highlightRange) {
  const host = $("custom-tracker-charts");
  if (!host) return;
  const activeTrackers = (dash?.custom_trackers || []).filter((t) => t && t.active !== false);
  host.replaceChildren();
  if (!activeTrackers.length) {
    host.hidden = true;
    return;
  }
  host.hidden = false;

  const seriesColors = [
    "var(--tb-series-1, var(--accent))",
    "var(--tb-series-2, var(--purple))",
    "var(--tb-series-3, var(--ok))",
    "var(--tb-series-4, var(--warm))",
  ];

  activeTrackers.forEach((trk, idx) => {
    const color = seriesColors[idx % seriesColors.length];
    const card = document.createElement("div");
    card.className = "card";

    const head = document.createElement("div");
    head.className = "row-between chart-card-head";
    const headLeft = document.createElement("div");
    headLeft.className = "row-inline";
    const title = document.createElement("h3");
    title.textContent = trk.label;
    headLeft.append(title);

    const isMulti = trk.cadence === "multi_daily" && trk.input_type !== "boolean";
    const curMode = isMulti ? state.trackerChartModes[trk.id] || "daily" : "daily";
    const chartBox = document.createElement("div");

    const drawTrackerChart = (mode) => {
      const flatKey = `tracker_${trk.key}`;
      const unitStr =
        trk.unit || (trk.input_type === "scale" ? `/${trk.scale_max || 5}` : "");
      if (mode === "time_of_day") {
        renderTimeOfDayChart(chartBox, trk.window_readings || [], {
          ariaLabel: `${trk.label} by time of day`,
          unit: unitStr,
          color,
          yMin: trk.input_type === "scale" ? Number(trk.scale_min || 1) : undefined,
          yMax: trk.input_type === "scale" ? Number(trk.scale_max || 5) : undefined,
          emptyText: `Log ${trk.label.toLowerCase()} readings across the day to see your intra-day curve.`,
        });
        return;
      }
      if (trk.input_type === "boolean" || trk.aggregation === "sum") {
        renderBarChart(chartBox, series, {
          ariaLabel: `${trk.label} daily chart`,
          key: flatKey,
          label: trk.label,
          unit: unitStr,
          color,
          markers,
          highlightRange,
          scrubDate: state.scrubDate,
          onScrub: (ds) => handleChartScrub(dash, ds),
          emptyText: `No ${trk.label.toLowerCase()} readings in this timeframe yet.`,
        });
        return;
      }
      renderLineChart(chartBox, series, {
        ariaLabel: `${trk.label} trend`,
        unit: unitStr,
        yMin: trk.input_type === "scale" ? Number(trk.scale_min || 1) : null,
        yMax: trk.input_type === "scale" ? Number(trk.scale_max || 5) : null,
        markers,
        highlightRange,
        scrubDate: state.scrubDate,
        onScrub: (ds) => handleChartScrub(dash, ds),
        emptyText: `No ${trk.label.toLowerCase()} readings in this timeframe yet.`,
        lines: [{ key: flatKey, label: trk.label, color, width: 2.2 }],
      });
    };

    if (isMulti) {
      const seg = document.createElement("div");
      seg.className = "tb-segmented segmented-pills";
      seg.setAttribute("role", "group");
      seg.setAttribute("aria-label", `${trk.label} chart view`);
      for (const [mKey, mLbl] of [
        ["daily", "Daily"],
        ["time_of_day", "Time of Day"],
      ]) {
        const b = document.createElement("button");
        b.type = "button";
        b.setAttribute("aria-pressed", String(curMode === mKey));
        const sp = document.createElement("span");
        sp.textContent = mLbl;
        b.append(sp);
        b.addEventListener("click", () => {
          state.trackerChartModes[trk.id] = /** @type {"daily" | "time_of_day"} */ (mKey);
          for (const sib of seg.querySelectorAll("button")) {
            sib.setAttribute("aria-pressed", String(sib === b));
          }
          drawTrackerChart(mKey);
        });
        seg.append(b);
      }
      headLeft.append(seg);
    }

    const legend = document.createElement("span");
    legend.className = "chart-legend";
    const dot = document.createElement("span");
    dot.className = "dot";
    dot.style.background = color;
    const unitStr = trk.unit || (trk.input_type === "scale" ? `/${trk.scale_max || 5}` : "");
    const aggLabel =
      trk.input_type === "boolean"
        ? `${trk.label} (Logged)`
        : trk.input_type === "scale"
          ? trk.cadence === "multi_daily"
            ? `${trk.label} avg (${unitStr})`
            : `${trk.label} (${unitStr})`
          : trk.aggregation === "sum"
            ? `${trk.label} total${unitStr ? ` (${unitStr})` : ""}`
            : trk.cadence === "multi_daily"
              ? `${trk.label} avg${unitStr ? ` (${unitStr})` : ""}`
              : `${trk.label}${unitStr ? ` (${unitStr})` : ""}`;
    legend.append(dot, document.createTextNode(aggLabel));

    head.append(headLeft, legend);
    card.append(head, chartBox);
    host.append(card);
    drawTrackerChart(curMode);
  });
}
