/* Habits — Clean 780px Interactive SVG Charts (1-3 Tap Bars & Continuous Metrics with 7d MA) */

import { makeUiIcon } from "toolbox-ui";

const SVG_NS = "http://www.w3.org/2000/svg";

const SCALE_PALETTE = [
  { line: "line-focus", dot: "dot-focus", swatch: "swatch-focus" },
  { line: "line-mood", dot: "dot-mood", swatch: "swatch-mood" },
  { line: "line-energy", dot: "dot-energy", swatch: "swatch-energy" },
];

function el(tag, attrs = {}, text = "") {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== undefined && v !== null) node.setAttribute(k, String(v));
  }
  if (text) node.textContent = text;
  return node;
}

function shortDate(iso) {
  const d = new Date(`${iso}T12:00:00`);
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function prettyDate(iso) {
  const d = new Date(`${iso}T12:00:00`);
  return d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

function shiftIso(iso, lagDays) {
  if (!lagDays) return iso;
  const d = new Date(`${iso}T12:00:00`);
  d.setDate(d.getDate() + lagDays);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function fmtVal(val, unit = "", isScale = false) {
  if (val == null || Number.isNaN(Number(val))) return "—";
  const n = Number(val);
  if (isScale) return `${n.toFixed(2)}/3`;
  const u = String(unit || "").trim();
  const sep = !u || u.startsWith("/") ? "" : " ";
  return `${n.toFixed(1)}${sep}${u}`;
}

function clampTooltipPixels(stage, tooltip, anchorSvgX, viewBoxWidth) {
  tooltip.hidden = false;
  const stageW = stage.clientWidth || viewBoxWidth;
  const tipW = tooltip.offsetWidth || 168;
  const pad = 8;
  const rawPx = (anchorSvgX / viewBoxWidth) * stageW;
  const leftPx = Math.max(pad, Math.min(stageW - tipW - pad, rawPx - tipW / 2));
  tooltip.style.left = `${leftPx.toFixed(1)}px`;
}

function fmtStepDelta(delta, unit = "", isScale = false) {
  if (delta == null || Number.isNaN(Number(delta))) return "";
  const n = Number(delta);
  const sign = n >= 0 ? "+" : "";
  if (isScale) return `${sign}${n.toFixed(2)}`;
  const u = String(unit || "").trim();
  if (u === "hrs") return `${sign}${n.toFixed(2)}h`;
  const sep = !u || u.startsWith("/") ? "" : " ";
  return `${sign}${n.toFixed(1)}${sep}${u}`;
}

function dayDiffIso(startIso, endIso) {
  const a = new Date(`${startIso}T12:00:00`);
  const b = new Date(`${endIso}T12:00:00`);
  return Math.round((b.getTime() - a.getTime()) / 86400000);
}

/**
 * Shared SCED Phase A vs Phase B overlay builder for time-series SVG charts.
 */
function buildScedContext(dates, overlayExperiment, lagDays, statMode) {
  if (!overlayExperiment || overlayExperiment.cadence === "session" || !overlayExperiment.start_date) {
    return null;
  }
  const imp = overlayExperiment.impact || {};
  const phaseChangeDate = shiftIso(String(overlayExperiment.start_date).slice(0, 10), lagDays);
  const splitIdx = dates.findIndex((d) => d >= phaseChangeDate);
  const hasSplit = splitIdx > 0 && splitIdx < dates.length;
  const aLvl = statMode === "mean" ? imp.off_avg : (imp.off_median ?? imp.off_avg);
  const bLvl = statMode === "mean" ? imp.on_avg : (imp.on_median ?? imp.on_avg);
  const aQ1 = imp.off_q1;
  const aQ3 = imp.off_q3;
  const bQ1 = imp.on_q1;
  const bQ3 = imp.on_q3;
  const delta = aLvl != null && bLvl != null ? Number(bLvl) - Number(aLvl) : null;
  const dir = imp.target_direction || "higher";
  const favorable = delta != null ? (dir === "lower" ? delta < 0 : delta > 0) : false;
  const isWarn = Boolean(imp.baseline_trending_favorable) || (delta != null && !favorable && Math.abs(delta) > 0.01);
  return {
    imp,
    phaseChangeDate,
    splitIdx,
    hasSplit,
    aLvl: aLvl != null ? Number(aLvl) : null,
    bLvl: bLvl != null ? Number(bLvl) : null,
    aQ1: aQ1 != null ? Number(aQ1) : null,
    aQ3: aQ3 != null ? Number(aQ3) : null,
    bQ1: bQ1 != null ? Number(bQ1) : null,
    bQ3: bQ3 != null ? Number(bQ3) : null,
    delta,
    favorable,
    isWarn,
    outlierSet: new Set(Array.isArray(imp.outlier_dates) ? imp.outlier_dates : []),
  };
}

function renderScedBackLayer(svg, sced, { padL, padR, padT, innerH, width, xFor, yFor }) {
  if (!sced || !sced.hasSplit) return;
  const splitX = (xFor(sced.splitIdx - 1) + xFor(sced.splitIdx)) / 2;
  svg.append(
    el("rect", {
      x: splitX.toFixed(1),
      y: padT - 4,
      width: Math.max(0, width - padR - splitX).toFixed(1),
      height: innerH + 6,
      rx: 4,
      class: "sced-phase-b-shade",
    }),
  );
  if (sced.aQ1 != null && sced.aQ3 != null) {
    const yTop = yFor(sced.aQ3);
    const yBot = yFor(sced.aQ1);
    svg.append(
      el("rect", {
        x: padL,
        y: Math.min(yTop, yBot).toFixed(1),
        width: Math.max(0, splitX - padL).toFixed(1),
        height: Math.max(2, Math.abs(yBot - yTop)).toFixed(1),
        class: "sced-iqr-a",
      }),
    );
  }
  if (sced.bQ1 != null && sced.bQ3 != null) {
    const yTop = yFor(sced.bQ3);
    const yBot = yFor(sced.bQ1);
    svg.append(
      el("rect", {
        x: splitX.toFixed(1),
        y: Math.min(yTop, yBot).toFixed(1),
        width: Math.max(0, width - padR - splitX).toFixed(1),
        height: Math.max(2, Math.abs(yBot - yTop)).toFixed(1),
        class: "sced-iqr-b",
      }),
    );
  }
}

function chartDimensions(container, { desktopW = 780, desktopH = 210, compactH = 172, desktopPadL = 56, compactPadL = 36, padT = 22, padB = 36 } = {}) {
  const measuredW = container?.clientWidth || window.innerWidth || desktopW;
  const isCompact = measuredW < 460;
  const width = isCompact ? Math.max(300, Math.min(360, Math.round(measuredW))) : desktopW;
  const height = isCompact ? compactH : desktopH;
  const padL = isCompact ? compactPadL : desktopPadL;
  const padR = isCompact ? 12 : 24;
  return {
    isCompact,
    width,
    height,
    padL,
    padR,
    padT: isCompact ? Math.max(18, padT - 4) : padT,
    padB: isCompact ? Math.max(26, padB - 6) : padB,
    innerW: width - padL - padR,
    innerH: height - (isCompact ? Math.max(18, padT - 4) : padT) - (isCompact ? Math.max(26, padB - 6) : padB),
  };
}

function renderScedFrontLayer(
  svg,
  sced,
  dates,
  { padL, padR, padT, padB, width, height, xFor, yFor, yMin, yMax, unit = "", isScale = false, isCompact = false },
) {
  if (!sced || !sced.hasSplit) return;
  const splitX = (xFor(sced.splitIdx - 1) + xFor(sced.splitIdx)) / 2;
  const leftBound = padL;
  const rightBound = width - padR;
  const aWidth = Math.max(0, splitX - leftBound);
  const bWidth = Math.max(0, rightBound - splitX);
  const lblY = isCompact ? padT - 8 : padT - 10;

  // Start divider cleanly below the phase label row so short edge labels never strike through it
  svg.append(
    el("line", {
      x1: splitX.toFixed(1),
      y1: (padT - 4).toFixed(1),
      x2: splitX.toFixed(1),
      y2: height - padB,
      class: "sced-phase-divider",
    }),
  );

  // Adaptive Phase A / Phase B labels strictly clamped inside [padL, width - padR]
  const charPx = isCompact ? 5.8 : 6.6;
  const estTextW = (s) => Math.ceil(s.length * charPx);

  let aLabel = "";
  if (isCompact) {
    if (aWidth >= 56) aLabel = "Phase A";
    else if (aWidth >= 14) aLabel = "A";
  } else if (aWidth >= 122) {
    aLabel = "Phase A · Baseline";
  } else if (aWidth >= 58) {
    aLabel = "Phase A";
  } else if (aWidth >= 16) {
    aLabel = "A";
  }

  let aEndX = leftBound;
  if (aLabel) {
    const aX = leftBound + (isCompact ? 2 : 4);
    aEndX = aX + estTextW(aLabel);
    svg.append(
      el(
        "text",
        {
          x: aX.toFixed(1),
          y: lblY,
          "text-anchor": "start",
          class: "sced-phase-tag",
        },
        aLabel,
      ),
    );
  }

  const bCandidates = isCompact
    ? ["Phase B · Trial", "Phase B", "B"]
    : ["Phase B · Trial", "Phase B", "B"];
  const minGap = 8;
  let bPlaced = false;
  for (const cand of bCandidates) {
    const w = estTextW(cand);
    const startX = Math.max(splitX + (isCompact ? 5 : 8), aEndX + minGap);
    if (startX + w <= rightBound) {
      svg.append(
        el(
          "text",
          {
            x: startX.toFixed(1),
            y: lblY,
            "text-anchor": "start",
            class: "sced-phase-tag sced-phase-b",
          },
          cand,
        ),
      );
      bPlaced = true;
      break;
    }
    // Right-align strictly at rightBound when Phase B is narrow (e.g. Days 1-5 of a 30d window)
    if (cand !== "Phase B · Trial" && rightBound - w >= aEndX + minGap) {
      if (cand === "B" || bWidth >= w + 4) {
        svg.append(
          el(
            "text",
            {
              x: rightBound.toFixed(1),
              y: lblY,
              "text-anchor": "end",
              class: "sced-phase-tag sced-phase-b",
            },
            cand,
          ),
        );
        bPlaced = true;
        break;
      }
    }
  }
  if (!bPlaced && rightBound - estTextW("B") >= leftBound) {
    svg.append(
      el(
        "text",
        {
          x: rightBound.toFixed(1),
          y: lblY,
          "text-anchor": "end",
          class: "sced-phase-tag sced-phase-b",
        },
        "B",
      ),
    );
  }

  if (sced.aLvl != null) {
    const yA = yFor(sced.aLvl);
    svg.append(
      el("line", {
        x1: padL,
        y1: yA.toFixed(1),
        x2: Math.max(padL, splitX - 3).toFixed(1),
        y2: yA.toFixed(1),
        class: "sced-level-a",
      }),
    );
  }
  if (sced.bLvl != null) {
    const yB = yFor(sced.bLvl);
    svg.append(
      el("line", {
        x1: (splitX + 3).toFixed(1),
        y1: yB.toFixed(1),
        x2: width - padR,
        y2: yB.toFixed(1),
        class: sced.isWarn ? "sced-level-b is-warn" : "sced-level-b",
      }),
    );
  }

  if (sced.aLvl != null && sced.bLvl != null && sced.delta != null) {
    const yA = yFor(sced.aLvl);
    const yB = yFor(sced.bLvl);
    if (Math.abs(yA - yB) > 8) {
      const stepText = fmtStepDelta(sced.delta, unit, isScale);
      const estStepW = Math.max(30, Math.ceil(stepText.length * (isCompact ? 6.6 : 7.4)));
      const fitsRight = splitX + 10 + estStepW <= rightBound;
      let bracketX;
      let labelX;
      let labelAnchor;
      if (fitsRight) {
        bracketX = splitX + 5;
        labelX = splitX + 10;
        labelAnchor = "start";
      } else {
        bracketX = Math.max(leftBound + 4, splitX - 5);
        const leftAnchorX = Math.max(leftBound + 4, splitX - 10);
        if (leftAnchorX - estStepW >= leftBound) {
          labelX = leftAnchorX;
          labelAnchor = "end";
        } else {
          labelX = leftBound + 2;
          labelAnchor = "start";
        }
      }
      svg.append(
        el("line", {
          x1: bracketX.toFixed(1),
          y1: yA.toFixed(1),
          x2: bracketX.toFixed(1),
          y2: yB.toFixed(1),
          class: sced.isWarn ? "sced-step-bracket is-warn" : "sced-step-bracket",
        }),
      );
      svg.append(
        el(
          "text",
          {
            x: labelX.toFixed(1),
            y: ((yA + yB) / 2 + 4).toFixed(1),
            "text-anchor": labelAnchor,
            class: sced.isWarn ? "sced-step-label is-warn num" : "sced-step-label num",
          },
          stepText,
        ),
      );
    }
  }

  // Subtle dashed baseline slope projection when baseline was already trending favorably
  const imp = sced.imp;
  if (
    imp.baseline_trending_favorable &&
    imp.baseline_slope != null &&
    imp.baseline_trend_intercept != null &&
    imp.baseline_trend_start_date
  ) {
    const startIdx = Math.max(0, dates.findIndex((d) => d >= imp.baseline_trend_start_date));
    const endIdx = Math.min(dates.length - 1, sced.splitIdx + 4);
    if (endIdx > startIdx) {
      const x1 = xFor(startIdx);
      const x2 = xFor(endIdx);
      const d1 = dayDiffIso(imp.baseline_trend_start_date, dates[startIdx]);
      const d2 = dayDiffIso(imp.baseline_trend_start_date, dates[endIdx]);
      const rawV1 = Number(imp.baseline_trend_intercept) + Number(imp.baseline_slope) * d1;
      const rawV2 = Number(imp.baseline_trend_intercept) + Number(imp.baseline_slope) * d2;
      const clampY = (v) => yFor(Math.max(yMin, Math.min(yMax, v)));
      svg.append(
        el("line", {
          x1: x1.toFixed(1),
          y1: clampY(rawV1).toFixed(1),
          x2: x2.toFixed(1),
          y2: clampY(rawV2).toFixed(1),
          class: "sced-baseline-trend",
        }),
      );
    }
  }
}

/**
 * Renders a 780px SVG chart for all enabled 1–3 tap-bar metrics with optional SCED phase-change overlay.
 */
export function renderScaleTrendChart(
  container,
  scaleSeriesList,
  windowDays = 30,
  {
    onSelectDate = null,
    overlayExperiment = null,
    overlapDates = [],
    statMode = "median",
    noteDates = null,
    selectedDate = "",
  } = {},
) {
  container.replaceChildren();
  const list = Array.isArray(scaleSeriesList) ? scaleSeriesList : [];
  if (!list.length) return;

  const dates = (list[0].points || []).map((p) => p.date);
  const hasAny = list.some((ms) => (ms.points || []).some((p) => p.value != null));
  if (!hasAny || !dates.length) {
    const empty = document.createElement("p");
    empty.className = "muted small-note";
    empty.textContent = `Log at least 2 days to plot the ${windowDays}-day chart.`;
    container.append(empty);
    return;
  }

  const lagDays = Number(list[0]?.lag_days ?? overlayExperiment?.impact?.target_lag_days ?? 0);
  const expDoneSet = new Set((overlayExperiment?.done_dates || []).map((d) => shiftIso(d, lagDays)));
  const expPartialSet = new Set((overlayExperiment?.partial_dates || []).map((d) => shiftIso(d, lagDays)));
  const overlapSet = new Set((Array.isArray(overlapDates) ? overlapDates : []).map((d) => shiftIso(d, lagDays)));
  const noteSet = noteDates instanceof Set ? noteDates : new Set(Array.isArray(noteDates) ? noteDates : []);
  const hasOverlay = Boolean(overlayExperiment && expDoneSet.size > 0);
  const hasOverlap = overlapSet.size > 0;
  const sced = buildScedContext(dates, overlayExperiment, lagDays, statMode);

  const stage = document.createElement("div");
  stage.className = "chart-stage";

  const { isCompact, width, height, padL, padR, padT, padB, innerW, innerH } = chartDimensions(container, {
    desktopW: 780,
    desktopH: sced?.hasSplit ? 236 : hasOverlay ? 210 : 194,
    compactH: sced?.hasSplit ? 184 : 168,
    desktopPadL: 52,
    compactPadL: 34,
    padT: sced?.hasSplit ? 28 : 22,
    padB: hasOverlay ? 40 : 32,
  });

  const svg = el("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: isCompact ? "trend-svg is-compact" : "trend-svg",
    role: "img",
    "aria-label": `${dates.length}-day ${list.map((m) => m.label).join(", ")} chart`,
  });

  const yFor = (val) => padT + innerH - ((val - 1) / 2) * innerH;
  const xFor = (idx) =>
    dates.length <= 1 ? padL + innerW / 2 : padL + (idx / (dates.length - 1)) * innerW;
  const colW = dates.length <= 1 ? innerW : innerW / (dates.length - 1);

  if (sced?.hasSplit) {
    renderScedBackLayer(svg, sced, { padL, padR, padT, innerH, width, xFor, yFor });
  }

  if (hasOverlay) {
    const bandW = Math.max(8, Math.min(28, colW * 0.72));
    dates.forEach((d, idx) => {
      if (!expDoneSet.has(d)) return;
      const x = xFor(idx);
      const isPartial = expPartialSet.has(d);
      if (!sced?.hasSplit) {
        svg.append(
          el("rect", {
            x: (x - bandW / 2).toFixed(1),
            y: padT - 4,
            width: bandW.toFixed(1),
            height: innerH + 8,
            rx: 4,
            class: isPartial ? "exp-overlay-band exp-overlay-partial" : "exp-overlay-band",
          }),
        );
      }
      svg.append(
        el("rect", {
          x: (x - Math.min(10, bandW / 2)).toFixed(1),
          y: height - padB + 4,
          width: Math.min(20, bandW).toFixed(1),
          height: 5,
          rx: 2.5,
          class: isPartial ? "exp-overlay-tick exp-overlay-partial" : "exp-overlay-tick",
        }),
      );
      if (overlapSet.has(d)) {
        svg.append(
          el("circle", {
            cx: x.toFixed(1),
            cy: (height - padB + 14).toFixed(1),
            r: 3,
            class: "exp-overlap-tick",
          }),
        );
      }
    });
  }

  const levelLabels = { 3: "High", 2: "Mid", 1: "Low" };
  for (const level of [1, 2, 3]) {
    const y = yFor(level);
    svg.append(el("line", { x1: padL, y1: y, x2: width - padR, y2: y, class: "chart-grid" }));
    svg.append(
      el("text", { x: padL - 10, y: y + 4, "text-anchor": "end", class: "chart-axis-label" }, levelLabels[level]),
    );
  }

  const guideLine = el("line", {
    x1: padL,
    y1: padT - 6,
    x2: padL,
    y2: height - padB,
    class: "chart-active-guide",
    visibility: "hidden",
  });
  svg.append(guideLine);

  // X-axis ticks
  const step = Math.max(1, Math.ceil(dates.length / (isCompact ? 3 : 6)));
  dates.forEach((d, idx) => {
    const isEdge = idx === 0 || idx === dates.length - 1;
    const isTick = idx % step === 0 && dates.length - 1 - idx >= Math.ceil(step / 2);
    if (isEdge || isTick) {
      const anchor = isCompact && idx === 0 ? "start" : isCompact && idx === dates.length - 1 ? "end" : "middle";
      svg.append(
        el(
          "text",
          { x: xFor(idx), y: height - 6, "text-anchor": anchor, class: "chart-axis-label" },
          shortDate(d),
        ),
      );
    }
  });

  if (sced?.hasSplit) {
    renderScedFrontLayer(svg, sced, dates, {
      padL,
      padR,
      padT,
      padB,
      width,
      height,
      xFor,
      yFor,
      yMin: 1,
      yMax: 3,
      unit: "",
      isScale: true,
      isCompact,
    });
  }

  // Draw series lines & dots (breaking connecting path cleanly across SCED phase divider)
  list.forEach((ms, sIdx) => {
    const pal = SCALE_PALETTE[sIdx % SCALE_PALETTE.length];
    if (sced?.hasSplit && sIdx === 0) {
      let pathA = "";
      let penA = false;
      let pathB = "";
      let penB = false;
      (ms.points || []).forEach((pt, idx) => {
        if (pt.value == null) {
          if (idx < sced.splitIdx) penA = false;
          else penB = false;
          return;
        }
        const x = xFor(idx);
        const y = yFor(pt.value);
        if (idx < sced.splitIdx) {
          pathA += `${penA ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)} `;
          penA = true;
        } else {
          pathB += `${penB ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)} `;
          penB = true;
        }
      });
      if (pathA) svg.append(el("path", { d: pathA.trim(), class: "chart-line sced-line-a" }));
      if (pathB) svg.append(el("path", { d: pathB.trim(), class: "chart-line sced-line-b" }));
    } else {
      let pathD = "";
      let penDown = false;
      (ms.points || []).forEach((pt, idx) => {
        if (pt.value == null) {
          penDown = false;
          return;
        }
        const x = xFor(idx);
        const y = yFor(pt.value);
        pathD += `${penDown ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)} `;
        penDown = true;
      });
      if (pathD) {
        svg.append(el("path", { d: pathD.trim(), class: `chart-line ${pal.line}` }));
      }
    }

    (ms.points || []).forEach((pt, idx) => {
      if (pt.value == null) return;
      const actionDate = shiftIso(pt.date, -lagDays);
      const hasNote = noteSet.has(actionDate);
      const isSel = Boolean(selectedDate && actionDate === selectedDate);
      const isOut = Boolean(sced?.hasSplit && sced.outlierSet.has(pt.date));
      const dotClasses = ["chart-dot"];
      if (sced?.hasSplit && sIdx === 0) {
        dotClasses.push(isOut ? "sced-dot-outlier" : idx >= sced.splitIdx ? "sced-dot-b" : "sced-dot-a");
      } else {
        dotClasses.push(pal.dot);
      }
      if (hasNote) dotClasses.push("has-note");
      if (isSel) dotClasses.push("is-selected");
      svg.append(
        el("circle", {
          cx: xFor(idx).toFixed(1),
          cy: yFor(pt.value).toFixed(1),
          r: isSel ? 5.8 : isOut ? 5 : sIdx === 0 ? 4.2 : 3.4,
          class: dotClasses.join(" "),
        }),
      );
    });
  });

  const tooltip = document.createElement("div");
  tooltip.className = "chart-tooltip";
  tooltip.setAttribute("role", "status");
  tooltip.hidden = true;

  let activeIdx = -1;
  let pinnedIdx = -1;

  const hideTooltip = () => {
    activeIdx = -1;
    pinnedIdx = -1;
    tooltip.hidden = true;
    guideLine.setAttribute("visibility", "hidden");
  };

  const showTooltipFor = (idx, { pin = false } = {}) => {
    const d = dates[idx];
    if (!d) return;
    const actionDate = shiftIso(d, -lagDays);
    activeIdx = idx;
    if (pin) pinnedIdx = idx;

    const x = xFor(idx);
    guideLine.setAttribute("x1", String(x));
    guideLine.setAttribute("x2", String(x));
    guideLine.setAttribute("visibility", "visible");

    tooltip.replaceChildren();
    const head = document.createElement("div");
    head.className = "chart-tooltip-head";
    const dt = document.createElement("strong");
    dt.textContent = prettyDate(d);
    head.append(dt);
    tooltip.append(head);

    const metricsEl = document.createElement("div");
    metricsEl.className = "chart-tooltip-metrics num";
    const parts = [];
    for (const ms of list) {
      const pt = ms.points?.[idx];
      if (pt?.value != null) parts.push(`${ms.label} ${fmtVal(pt.value, "", true)}`);
    }
    metricsEl.textContent = parts.join(" · ") || "No ratings";
    tooltip.append(metricsEl);

    if (sced?.hasSplit) {
      const ph = document.createElement("div");
      ph.className = "tiny muted";
      ph.textContent = idx >= sced.splitIdx ? "Phase B · Trial" : "Phase A · Baseline";
      tooltip.append(ph);
      if (sced.outlierSet.has(d)) {
        const outEl = document.createElement("div");
        outEl.className = "chart-tooltip-warn";
        outEl.textContent = "Outlier day (median resists pull)";
        tooltip.append(outEl);
      }
    }

    if (hasOverlay && expDoneSet.has(d)) {
      const ov = document.createElement("div");
      ov.className = "chart-tooltip-exp";
      ov.textContent = `${overlayExperiment.title}: ${expPartialSet.has(d) ? "Partial" : "Done"}`;
      tooltip.append(ov);
    }
    if (noteSet.has(actionDate)) {
      const nBadge = document.createElement("div");
      nBadge.className = "chart-tooltip-note";
      nBadge.textContent = "Has lab field note";
      tooltip.append(nBadge);
    }
    if (overlapSet.has(d)) {
      const cf = document.createElement("div");
      cf.className = "chart-tooltip-warn";
      cf.textContent = "Concurrent trial overlap (possible confounding)";
      tooltip.append(cf);
    }

    if (typeof onSelectDate === "function") {
      const foot = document.createElement("div");
      foot.className = "chart-tooltip-foot";
      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "inline-link-btn";
      const lbl = document.createElement("span");
      lbl.textContent = "Inspect day";
      openBtn.append(lbl, makeUiIcon("arrow-right"));
      openBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        onSelectDate(actionDate);
      });
      foot.append(openBtn);
      tooltip.append(foot);
    }

    clampTooltipPixels(stage, tooltip, x, width);
  };

  const validDateIndices = [];
  dates.forEach((d, idx) => {
    const anyVal = list.some((ms) => ms.points?.[idx]?.value != null);
    if (anyVal || (hasOverlay && expDoneSet.has(d))) validDateIndices.push(idx);
  });

  if (isCompact) {
    // Compact mobile: tap anywhere on the chart to inspect nearest day (avoids 28 tiny 11px button columns)
    svg.style.cursor = "pointer";
    svg.addEventListener("click", (ev) => {
      if (!validDateIndices.length) return;
      const rect = svg.getBoundingClientRect();
      if (!rect.width) return;
      const svgX = ((ev.clientX - rect.left) / rect.width) * width;
      let nearest = validDateIndices[0];
      let bestDist = Infinity;
      for (const idx of validDateIndices) {
        const dist = Math.abs(xFor(idx) - svgX);
        if (dist < bestDist) {
          bestDist = dist;
          nearest = idx;
        }
      }
      if (pinnedIdx === nearest && typeof onSelectDate === "function") {
        onSelectDate(shiftIso(dates[nearest], -lagDays));
        return;
      }
      showTooltipFor(nearest, { pin: true });
    });
  } else {
    const hitW = Math.max(26, Math.min(36, colW));
    const hitLayer = el("g", { class: "chart-hit-layer" });
    for (const idx of validDateIndices) {
      const d = dates[idx];
      const actionDate = shiftIso(d, -lagDays);
      const x = xFor(idx);
      const hit = el("rect", {
        x: Math.max(padL - 4, x - hitW / 2).toFixed(1),
        y: padT - 4,
        width: hitW.toFixed(1),
        height: innerH + 10,
        class: "chart-hit-col",
        tabindex: "0",
        role: "button",
        "aria-label": `${prettyDate(d)} details`,
      });
      let lastPointerType = "";
      hit.addEventListener("pointerdown", (ev) => {
        lastPointerType = ev.pointerType || "";
      });
      hit.addEventListener("pointerenter", (ev) => {
        if (ev.pointerType === "mouse") showTooltipFor(idx, { pin: false });
      });
      hit.addEventListener("focus", () => {
        if (lastPointerType === "touch") return;
        showTooltipFor(idx, { pin: false });
      });
      hit.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const isTouch =
          ev.pointerType === "touch" ||
          ev.pointerType === "pen" ||
          window.matchMedia("(pointer: coarse)").matches;
        if (isTouch && pinnedIdx !== idx) {
          showTooltipFor(idx, { pin: true });
          return;
        }
        if (typeof onSelectDate === "function") onSelectDate(actionDate);
      });
      hit.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          if (typeof onSelectDate === "function") onSelectDate(actionDate);
        } else if (ev.key === "Escape") {
          hideTooltip();
        }
      });
      hitLayer.append(hit);
    }

    svg.append(hitLayer);
    svg.addEventListener("click", () => {
      if (pinnedIdx !== -1) hideTooltip();
    });
  }
  stage.addEventListener("pointerleave", (ev) => {
    if (ev.pointerType === "mouse" && pinnedIdx === -1) hideTooltip();
  });
  stage.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && activeIdx !== -1) hideTooltip();
  });

  stage.append(svg, tooltip);
  container.append(stage);

  const legend = document.createElement("div");
  legend.className = "chart-legend";
  if (sced?.hasSplit) {
    const statWord = statMode === "mean" ? "mean" : "median";
    const scedItems = [
      ["swatch-ma7", `Phase A ${statWord} + IQR`],
      ["swatch-exp", `Phase B ${statWord} + IQR`],
      ["swatch-continuous", list[0].label],
    ];
    if (sced.imp.baseline_trending_favorable) {
      scedItems.push(["swatch-overlap", "Baseline slope"]);
    }
    if (sced.outlierSet.size > 0) {
      scedItems.push(["swatch-overlap", "Outlier day"]);
    }
    for (const [cls, text] of scedItems) {
      const item = document.createElement("span");
      item.className = "legend-item";
      const sw = document.createElement("span");
      sw.className = `legend-swatch ${cls}`;
      item.append(sw, document.createTextNode(text));
      legend.append(item);
    }
  } else {
    list.forEach((ms, sIdx) => {
      const pal = SCALE_PALETTE[sIdx % SCALE_PALETTE.length];
      const item = document.createElement("span");
      item.className = "legend-item";
      const sw = document.createElement("span");
      sw.className = `legend-swatch ${pal.swatch}`;
      item.append(sw, document.createTextNode(ms.label));
      legend.append(item);
    });
    if (hasOverlay) {
      const item = document.createElement("span");
      item.className = "legend-item";
      const sw = document.createElement("span");
      sw.className = "legend-swatch swatch-exp";
      item.append(sw, document.createTextNode(`Trial: ${overlayExperiment.title.slice(0, 24)}`));
      legend.append(item);
    }
  }
  if (noteSet.size > 0) {
    const item = document.createElement("span");
    item.className = "legend-item";
    const sw = document.createElement("span");
    sw.className = "legend-swatch swatch-note-ring";
    item.append(sw, document.createTextNode("Field note"));
    legend.append(item);
  }
  if (hasOverlap) {
    const item = document.createElement("span");
    item.className = "legend-item";
    const sw = document.createElement("span");
    sw.className = "legend-swatch swatch-overlap";
    item.append(sw, document.createTextNode("Overlap with another trial"));
    legend.append(item);
  }
  container.append(legend);
}

/**
 * Renders a 780px auto-scaled SVG chart for a continuous numeric metric (e.g. Sleep hrs, HRV ms)
 * with SCED phase-change divider, Phase A/B level lines, IQR ribbons, outlier highlights, and day inspection.
 */
export function renderContinuousChart(
  container,
  metricSeries,
  {
    onSelectDate = null,
    overlayExperiment = null,
    overlapDates = [],
    statMode = "median",
    noteDates = null,
    selectedDate = "",
  } = {},
) {
  container.replaceChildren();
  const points = Array.isArray(metricSeries?.points) ? metricSeries.points : [];
  const validVals = points.map((p) => p.value).filter((v) => v != null);
  if (!validVals.length) {
    const empty = document.createElement("p");
    empty.className = "muted small-note";
    empty.textContent =
      metricSeries?.source === "health"
        ? `No ${metricSeries.label} readings synced from Health yet.`
        : `Log ${metricSeries?.label || "values"} to plot the trend.`;
    container.append(empty);
    return;
  }

  const unit = String(metricSeries.unit || "").trim();
  const lagDays = Number(metricSeries.lag_days ?? overlayExperiment?.impact?.target_lag_days ?? 0);
  const dates = points.map((p) => p.date);

  const expDoneSet = new Set(
    (overlayExperiment?.done_dates || []).map((d) => shiftIso(d, lagDays)),
  );
  const expPartialSet = new Set(
    (overlayExperiment?.partial_dates || []).map((d) => shiftIso(d, lagDays)),
  );
  const overlapSet = new Set(
    (Array.isArray(overlapDates) ? overlapDates : []).map((d) => shiftIso(d, lagDays)),
  );
  const noteSet = noteDates instanceof Set ? noteDates : new Set(Array.isArray(noteDates) ? noteDates : []);
  const hasOverlay = Boolean(overlayExperiment && expDoneSet.size > 0);
  const hasOverlap = overlapSet.size > 0;
  const sced = buildScedContext(dates, overlayExperiment, lagDays, statMode);

  const rawMin = Math.min(...validVals);
  const rawMax = Math.max(...validVals);
  const span = Math.max(rawMax - rawMin, unit === "hrs" ? 1.5 : 2.0);
  const yMin = Math.max(0, Math.floor((rawMin - span * 0.15) * 2) / 2);
  const yMax = Math.ceil((rawMax + span * 0.15) * 2) / 2;
  const yMid = (yMin + yMax) / 2;

  const stage = document.createElement("div");
  stage.className = "chart-stage";

  const { isCompact, width, height, padL, padR, padT, padB, innerW, innerH } = chartDimensions(container, {
    desktopW: 780,
    desktopH: sced?.hasSplit ? 236 : hasOverlay ? 210 : 194,
    compactH: sced?.hasSplit ? 184 : 168,
    desktopPadL: 56,
    compactPadL: 34,
    padT: sced?.hasSplit ? 28 : 20,
    padB: hasOverlay ? 40 : 32,
  });

  const svg = el("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: isCompact ? "trend-svg is-compact" : "trend-svg",
    role: "img",
    "aria-label": `${points.length}-day ${metricSeries.label} (${unit}) chart`,
  });

  const yFor = (val) => padT + innerH - ((val - yMin) / Math.max(0.01, yMax - yMin)) * innerH;
  const xFor = (idx) =>
    points.length <= 1 ? padL + innerW / 2 : padL + (idx / (points.length - 1)) * innerW;
  const colW = points.length <= 1 ? innerW : innerW / (points.length - 1);

  if (sced?.hasSplit) {
    renderScedBackLayer(svg, sced, { padL, padR, padT, innerH, width, xFor, yFor });
  }

  if (hasOverlay) {
    const bandW = Math.max(8, Math.min(28, colW * 0.72));
    points.forEach((pt, idx) => {
      if (!expDoneSet.has(pt.date)) return;
      const x = xFor(idx);
      const isPartial = expPartialSet.has(pt.date);
      if (!sced?.hasSplit) {
        svg.append(
          el("rect", {
            x: (x - bandW / 2).toFixed(1),
            y: padT - 4,
            width: bandW.toFixed(1),
            height: innerH + 8,
            rx: 4,
            class: isPartial ? "exp-overlay-band exp-overlay-partial" : "exp-overlay-band",
          }),
        );
      }
      svg.append(
        el("rect", {
          x: (x - Math.min(10, bandW / 2)).toFixed(1),
          y: height - padB + 4,
          width: Math.min(20, bandW).toFixed(1),
          height: 5,
          rx: 2.5,
          class: isPartial ? "exp-overlay-tick exp-overlay-partial" : "exp-overlay-tick",
        }),
      );
      if (overlapSet.has(pt.date)) {
        svg.append(
          el("circle", {
            cx: x.toFixed(1),
            cy: (height - padB + 14).toFixed(1),
            r: 3,
            class: "exp-overlap-tick",
          }),
        );
      }
    });
  }

  for (const level of [yMin, yMid, yMax]) {
    const y = yFor(level);
    svg.append(el("line", { x1: padL, y1: y, x2: width - padR, y2: y, class: "chart-grid" }));
    const lblText = Number.isInteger(level) ? String(level) : level.toFixed(1);
    svg.append(
      el("text", { x: padL - 10, y: y + 4, "text-anchor": "end", class: "chart-axis-label" }, lblText),
    );
  }

  const guideLine = el("line", {
    x1: padL,
    y1: padT - 6,
    x2: padL,
    y2: height - padB,
    class: "chart-active-guide",
    visibility: "hidden",
  });
  svg.append(guideLine);

  const step = Math.max(1, Math.ceil(points.length / (isCompact ? 3 : 6)));
  points.forEach((pt, idx) => {
    const isEdge = idx === 0 || idx === points.length - 1;
    const isTick = idx % step === 0 && points.length - 1 - idx >= Math.ceil(step / 2);
    if (isEdge || isTick) {
      const anchor = isCompact && idx === 0 ? "start" : isCompact && idx === points.length - 1 ? "end" : "middle";
      svg.append(
        el("text", { x: xFor(idx), y: height - 6, "text-anchor": anchor, class: "chart-axis-label" }, shortDate(pt.date)),
      );
    }
  });

  if (sced?.hasSplit) {
    renderScedFrontLayer(svg, sced, dates, {
      padL,
      padR,
      padT,
      padB,
      width,
      height,
      xFor,
      yFor,
      yMin,
      yMax,
      unit,
      isScale: false,
      isCompact,
    });
    // Broken connecting path across Phase A -> Phase B boundary
    let pathA = "";
    let downA = false;
    let pathB = "";
    let downB = false;
    points.forEach((pt, idx) => {
      const x = xFor(idx);
      if (pt.value != null) {
        if (idx < sced.splitIdx) {
          pathA += `${downA ? "L" : "M"}${x.toFixed(1)},${yFor(pt.value).toFixed(1)} `;
          downA = true;
        } else {
          pathB += `${downB ? "L" : "M"}${x.toFixed(1)},${yFor(pt.value).toFixed(1)} `;
          downB = true;
        }
      } else if (idx < sced.splitIdx) {
        downA = false;
      } else {
        downB = false;
      }
    });
    if (pathA) svg.append(el("path", { d: pathA.trim(), class: "chart-line sced-line-a" }));
    if (pathB) svg.append(el("path", { d: pathB.trim(), class: "chart-line sced-line-b" }));
  } else {
    let dailyD = "";
    let down = false;
    let maD = "";
    let maDown = false;
    points.forEach((pt, idx) => {
      const x = xFor(idx);
      if (pt.value != null) {
        dailyD += `${down ? "L" : "M"}${x.toFixed(1)},${yFor(pt.value).toFixed(1)} `;
        down = true;
      } else {
        down = false;
      }
      if (pt.ma7 != null) {
        maD += `${maDown ? "L" : "M"}${x.toFixed(1)},${yFor(pt.ma7).toFixed(1)} `;
        maDown = true;
      } else {
        maDown = false;
      }
    });
    if (dailyD) svg.append(el("path", { d: dailyD.trim(), class: "chart-line line-continuous" }));
    if (maD) svg.append(el("path", { d: maD.trim(), class: "chart-line line-ma7" }));
  }

  points.forEach((pt, idx) => {
    if (pt.value == null) return;
    const actionDate = shiftIso(pt.date, -lagDays);
    const hasNote = noteSet.has(actionDate);
    const isSel = Boolean(selectedDate && actionDate === selectedDate);
    const isOut = Boolean(sced?.hasSplit && sced.outlierSet.has(pt.date));
    const dotClasses = ["chart-dot"];
    if (sced?.hasSplit) {
      dotClasses.push(isOut ? "sced-dot-outlier" : idx >= sced.splitIdx ? "sced-dot-b" : "sced-dot-a");
    } else {
      dotClasses.push("dot-continuous");
    }
    if (hasNote) dotClasses.push("has-note");
    if (isSel) dotClasses.push("is-selected");
    svg.append(
      el("circle", {
        cx: xFor(idx).toFixed(1),
        cy: yFor(pt.value).toFixed(1),
        r: isSel ? 5.8 : isOut ? 5 : 4,
        class: dotClasses.join(" "),
      }),
    );
  });

  const tooltip = document.createElement("div");
  tooltip.className = "chart-tooltip";
  tooltip.setAttribute("role", "status");
  tooltip.hidden = true;

  let activeIdx = -1;
  let pinnedIdx = -1;
  const hideTooltip = () => {
    activeIdx = -1;
    pinnedIdx = -1;
    tooltip.hidden = true;
    guideLine.setAttribute("visibility", "hidden");
  };

  const showTooltipFor = (idx, { pin = false } = {}) => {
    const pt = points[idx];
    if (!pt) return;
    const actionDate = shiftIso(pt.date, -lagDays);
    activeIdx = idx;
    if (pin) pinnedIdx = idx;

    const x = xFor(idx);
    guideLine.setAttribute("x1", String(x));
    guideLine.setAttribute("x2", String(x));
    guideLine.setAttribute("visibility", "visible");

    tooltip.replaceChildren();
    const head = document.createElement("div");
    head.className = "chart-tooltip-head";
    const dt = document.createElement("strong");
    dt.textContent = prettyDate(pt.date);
    head.append(dt);
    if (pt.source === "health") {
      const b = document.createElement("span");
      b.className = "badge badge-accent";
      b.textContent = "Health";
      head.append(b);
    }
    tooltip.append(head);

    const metricsEl = document.createElement("div");
    metricsEl.className = "chart-tooltip-metrics num";
    const bits = [];
    if (pt.value != null) bits.push(`${metricSeries.label}: ${fmtVal(pt.value, unit)}`);
    if (!sced?.hasSplit && pt.ma7 != null) bits.push(`7d avg ${fmtVal(pt.ma7, unit)}`);
    metricsEl.textContent = bits.join(" · ") || "No reading";
    tooltip.append(metricsEl);

    if (sced?.hasSplit) {
      const ph = document.createElement("div");
      ph.className = "tiny muted";
      ph.textContent = idx >= sced.splitIdx ? "Phase B · Trial" : "Phase A · Baseline";
      tooltip.append(ph);
      if (sced.outlierSet.has(pt.date)) {
        const outEl = document.createElement("div");
        outEl.className = "chart-tooltip-warn";
        outEl.textContent = "Outlier reading (median resists pull)";
        tooltip.append(outEl);
      } else if (idx >= sced.splitIdx && pt.value != null && sced.aLvl != null) {
        const vsBase = document.createElement("div");
        vsBase.className = "tiny muted num";
        vsBase.textContent = `${fmtStepDelta(Number(pt.value) - sced.aLvl, unit)} vs Phase A ${statMode}`;
        tooltip.append(vsBase);
      }
    }

    if (hasOverlay && expDoneSet.has(pt.date)) {
      const ov = document.createElement("div");
      ov.className = "chart-tooltip-exp";
      const lagNote = lagDays ? " (prior day)" : "";
      ov.textContent = `${overlayExperiment.title}${lagNote}: ${expPartialSet.has(pt.date) ? "Partial" : "Done"}`;
      tooltip.append(ov);
    }
    if (noteSet.has(actionDate)) {
      const nBadge = document.createElement("div");
      nBadge.className = "chart-tooltip-note";
      nBadge.textContent = "Has lab field note";
      tooltip.append(nBadge);
    }
    if (overlapSet.has(pt.date)) {
      const cf = document.createElement("div");
      cf.className = "chart-tooltip-warn";
      cf.textContent = "Concurrent trial overlap (possible confounding)";
      tooltip.append(cf);
    }

    if (typeof onSelectDate === "function") {
      const foot = document.createElement("div");
      foot.className = "chart-tooltip-foot";
      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "inline-link-btn";
      const lbl = document.createElement("span");
      lbl.textContent = "Inspect day";
      openBtn.append(lbl, makeUiIcon("arrow-right"));
      openBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        onSelectDate(actionDate);
      });
      foot.append(openBtn);
      tooltip.append(foot);
    }

    clampTooltipPixels(stage, tooltip, x, width);
  };

  const validPtIndices = [];
  points.forEach((pt, idx) => {
    if (pt.value != null || (hasOverlay && expDoneSet.has(pt.date))) validPtIndices.push(idx);
  });

  if (isCompact) {
    svg.style.cursor = "pointer";
    svg.addEventListener("click", (ev) => {
      if (!validPtIndices.length) return;
      const rect = svg.getBoundingClientRect();
      if (!rect.width) return;
      const svgX = ((ev.clientX - rect.left) / rect.width) * width;
      let nearest = validPtIndices[0];
      let bestDist = Infinity;
      for (const idx of validPtIndices) {
        const dist = Math.abs(xFor(idx) - svgX);
        if (dist < bestDist) {
          bestDist = dist;
          nearest = idx;
        }
      }
      if (pinnedIdx === nearest && typeof onSelectDate === "function") {
        onSelectDate(shiftIso(points[nearest].date, -lagDays));
        return;
      }
      showTooltipFor(nearest, { pin: true });
    });
  } else {
    const hitW = Math.max(26, Math.min(36, colW));
    const hitLayer = el("g", { class: "chart-hit-layer" });
    for (const idx of validPtIndices) {
      const pt = points[idx];
      const actionDate = shiftIso(pt.date, -lagDays);
      const x = xFor(idx);
      const hit = el("rect", {
        x: Math.max(padL - 4, x - hitW / 2).toFixed(1),
        y: padT - 4,
        width: hitW.toFixed(1),
        height: innerH + 10,
        class: "chart-hit-col",
        tabindex: "0",
        role: "button",
        "aria-label": `${prettyDate(pt.date)}: ${fmtVal(pt.value, unit)}`,
      });
      let lastPointerType = "";
      hit.addEventListener("pointerdown", (ev) => {
        lastPointerType = ev.pointerType || "";
      });
      hit.addEventListener("pointerenter", (ev) => {
        if (ev.pointerType === "mouse") showTooltipFor(idx, { pin: false });
      });
      hit.addEventListener("focus", () => {
        if (lastPointerType === "touch") return;
        showTooltipFor(idx, { pin: false });
      });
      hit.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const isTouch =
          ev.pointerType === "touch" ||
          ev.pointerType === "pen" ||
          window.matchMedia("(pointer: coarse)").matches;
        if (isTouch && pinnedIdx !== idx) {
          showTooltipFor(idx, { pin: true });
          return;
        }
        if (typeof onSelectDate === "function") onSelectDate(actionDate);
      });
      hit.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          if (typeof onSelectDate === "function") onSelectDate(actionDate);
        } else if (ev.key === "Escape") {
          hideTooltip();
        }
      });
      hitLayer.append(hit);
    }

    svg.append(hitLayer);
    svg.addEventListener("click", () => {
      if (pinnedIdx !== -1) hideTooltip();
    });
  }
  stage.addEventListener("pointerleave", (ev) => {
    if (ev.pointerType === "mouse" && pinnedIdx === -1) hideTooltip();
  });
  stage.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && activeIdx !== -1) hideTooltip();
  });

  stage.append(svg, tooltip);
  container.append(stage);

  const legend = document.createElement("div");
  legend.className = "chart-legend";
  /** @type {Array<[string, string]>} */
  const items = [];
  if (sced?.hasSplit) {
    const statWord = statMode === "mean" ? "mean" : "median";
    items.push(["swatch-ma7", `Phase A ${statWord} + IQR`]);
    items.push(["swatch-exp", `Phase B ${statWord} + IQR`]);
    items.push(["swatch-continuous", `${metricSeries.label}${unit ? ` (${unit})` : ""}`]);
    if (sced.imp.baseline_trending_favorable) {
      items.push(["swatch-overlap", "Baseline slope"]);
    }
    if (sced.outlierSet.size > 0) {
      items.push(["swatch-overlap", "Outlier reading"]);
    }
  } else {
    items.push(["swatch-continuous", `${metricSeries.label}${unit ? ` (${unit})` : ""}`]);
    items.push(["swatch-ma7", "7-day avg"]);
    if (hasOverlay) {
      items.push([
        "swatch-exp",
        `Trial: ${overlayExperiment.title.slice(0, 22)}${lagDays ? " (+1d)" : ""}`,
      ]);
    }
  }
  if (noteSet.size > 0) {
    items.push(["swatch-note-ring", "Field note"]);
  }
  if (hasOverlap) {
    items.push(["swatch-overlap", "Overlap with another trial"]);
  }
  for (const [cls, text] of items) {
    const item = document.createElement("span");
    item.className = "legend-item";
    const sw = document.createElement("span");
    sw.className = `legend-swatch ${cls}`;
    item.append(sw, document.createTextNode(text));
    legend.append(item);
  }
  if (metricSeries.avg != null) {
    const avgNote = document.createElement("span");
    avgNote.className = "muted tiny num";
    avgNote.style.marginInlineStart = "auto";
    avgNote.textContent = `Avg ${fmtVal(metricSeries.avg, unit)} · ${metricSeries.logged_days}d`;
    legend.append(avgNote);
  }
  container.append(legend);
}

function fmtMinutes12h(totalMins) {
  const m = ((Math.round(Number(totalMins)) % 1440) + 1440) % 1440;
  const h = Math.floor(m / 60);
  const min = m % 60;
  const ampm = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 || 12;
  return `${h12}:${String(min).padStart(2, "0")} ${ampm}`;
}

/**
 * Renders a 780px interactive SVG Scatter Plot (Variable on X vs Outcome on Y) for
 * continuous & timed daily experiments (e.g. magnesium taken time -> next-morning sleep,
 * protein grams -> Focus, walk minutes -> resting HR).
 */
export function renderScatterChart(
  container,
  exp,
  outcomeSpec,
  { onSelectDate = null, selectedDate = "" } = {},
) {
  container.replaceChildren();
  const points = Array.isArray(exp?.impact?.scatter_points) ? exp.impact.scatter_points : [];
  if (!points.length) {
    const empty = document.createElement("p");
    empty.className = "muted small-note";
    empty.textContent = "Log paired variable and outcome days to plot the scatter correlation.";
    container.append(empty);
    return;
  }

  const vcfg = exp.variable_config || {};
  const isTimeX = vcfg.type === "timed" || vcfg.type === "health_time" || vcfg.unit === "time";
  const isScaleY = outcomeSpec?.type === "scale_1_3";
  const yUnit = String(outcomeSpec?.unit || "").trim();
  const xUnit = String(vcfg.unit || "").trim();
  const overlapSet = new Set(Array.isArray(exp.overlap_dates) ? exp.overlap_dates : []);
  const split = exp.impact?.timing_insight || null;

  const xs = points.map((p) => Number(p.x));
  const ys = points.map((p) => Number(p.y));
  const rawXMin = Math.min(...xs);
  const rawXMax = Math.max(...xs);
  const xSpan = Math.max(rawXMax - rawXMin, isTimeX ? 60 : 4);
  const xMin = rawXMin - xSpan * 0.1;
  const xMax = rawXMax + xSpan * 0.1;

  let yMin = 1;
  let yMax = 3;
  if (!isScaleY) {
    const rawYMin = Math.min(...ys);
    const rawYMax = Math.max(...ys);
    const ySpan = Math.max(rawYMax - rawYMin, yUnit === "hrs" ? 1.5 : 2.0);
    yMin = Math.max(0, Math.floor((rawYMin - ySpan * 0.18) * 2) / 2);
    yMax = Math.ceil((rawYMax + ySpan * 0.18) * 2) / 2;
  }
  const yMid = (yMin + yMax) / 2;

  const stage = document.createElement("div");
  stage.className = "chart-stage";

  const { isCompact, width, height, padL, padR, padT, padB, innerW, innerH } = chartDimensions(container, {
    desktopW: 780,
    desktopH: 224,
    compactH: 180,
    desktopPadL: 56,
    compactPadL: 36,
    padT: 22,
    padB: 38,
  });

  const svg = el("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: isCompact ? "trend-svg is-compact" : "trend-svg",
    role: "img",
    "aria-label": `${vcfg.label || "Variable"} vs ${outcomeSpec?.label || "Outcome"} scatter plot`,
  });

  const xFor = (val) => padL + ((val - xMin) / Math.max(0.01, xMax - xMin)) * innerW;
  const yFor = (val) => padT + innerH - ((val - yMin) / Math.max(0.01, yMax - yMin)) * innerH;

  // Y gridlines
  const yTicks = isScaleY ? [1, 2, 3] : [yMin, yMid, yMax];
  for (const lv of yTicks) {
    const y = yFor(lv);
    svg.append(el("line", { x1: padL, y1: y, x2: width - padR, y2: y, class: "chart-grid" }));
    const lbl = isScaleY
      ? outcomeSpec?.options?.[String(lv)] || String(lv)
      : Number.isInteger(lv)
        ? String(lv)
        : lv.toFixed(1);
    svg.append(el("text", { x: padL - 10, y: y + 4, "text-anchor": "end", class: "chart-axis-label" }, lbl));
  }

  // X ticks
  const tickCount = isCompact ? 2 : 3;
  for (let i = 0; i <= tickCount; i += 1) {
    const xv = xMin + (i / tickCount) * (xMax - xMin);
    const x = xFor(xv);
    const lbl = isTimeX
      ? fmtMinutes12h(xv)
      : `${Math.abs(xv - Math.round(xv)) < 0.1 ? Math.round(xv) : xv.toFixed(1)}${xUnit && xUnit !== "time" ? ` ${xUnit}` : ""}`;
    const anchor = isCompact && i === 0 ? "start" : isCompact && i === tickCount ? "end" : "middle";
    svg.append(el("text", { x, y: height - 8, "text-anchor": anchor, class: "chart-axis-label" }, lbl));
  }

  // Median split reference line & group averages
  if (split && split.cutoff_x != null) {
    const cx = xFor(Number(split.cutoff_x));
    svg.append(
      el("line", {
        x1: cx.toFixed(1),
        y1: padT - 4,
        x2: cx.toFixed(1),
        y2: height - padB,
        class: "scatter-split-line",
      }),
    );
    if (split.low_avg != null) {
      const ly = yFor(Number(split.low_avg));
      svg.append(
        el("line", {
          x1: padL,
          y1: ly.toFixed(1),
          x2: cx.toFixed(1),
          y2: ly.toFixed(1),
          class: "scatter-mean-line",
        }),
      );
    }
    if (split.high_avg != null) {
      const hy = yFor(Number(split.high_avg));
      svg.append(
        el("line", {
          x1: cx.toFixed(1),
          y1: hy.toFixed(1),
          x2: width - padR,
          y2: hy.toFixed(1),
          class: "scatter-mean-line is-high",
        }),
      );
    }
  }

  const tooltip = document.createElement("div");
  tooltip.className = "chart-tooltip";
  tooltip.setAttribute("role", "status");
  tooltip.hidden = true;

  let pinnedDate = "";
  const showTip = (pt, sx, { pin = false } = {}) => {
    if (pin) pinnedDate = pt.date;
    tooltip.replaceChildren();
    const head = document.createElement("div");
    head.className = "chart-tooltip-head";
    const dt = document.createElement("strong");
    dt.textContent = prettyDate(pt.date);
    head.append(dt);
    if (pt.source === "health") {
      const hb = document.createElement("span");
      hb.className = "badge badge-accent";
      hb.textContent = "Health";
      head.append(hb);
    }
    tooltip.append(head);

    const row = document.createElement("div");
    row.className = "chart-tooltip-metrics num";
    row.textContent = `${vcfg.label || "Input"}: ${pt.x_display} · ${outcomeSpec?.label || "Outcome"}: ${fmtVal(pt.y, yUnit, isScaleY)}`;
    tooltip.append(row);

    if (pt.note) {
      const nEl = document.createElement("div");
      nEl.className = "chart-tooltip-note";
      nEl.textContent = pt.note;
      tooltip.append(nEl);
    }
    if (overlapSet.has(pt.date)) {
      const cf = document.createElement("div");
      cf.className = "chart-tooltip-warn";
      cf.textContent = "Same-outcome overlap day";
      tooltip.append(cf);
    }
    if (typeof onSelectDate === "function") {
      const foot = document.createElement("div");
      foot.className = "chart-tooltip-foot";
      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "inline-link-btn";
      const lbl = document.createElement("span");
      lbl.textContent = "Inspect day";
      openBtn.append(lbl, makeUiIcon("arrow-right"));
      openBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        onSelectDate(pt.date);
      });
      foot.append(openBtn);
      tooltip.append(foot);
    }
    clampTooltipPixels(stage, tooltip, sx, width);
  };

  let anyScatterNotes = false;
  points.forEach((pt) => {
    const cx = xFor(Number(pt.x));
    const cy = yFor(Number(pt.y));
    const isOv = overlapSet.has(pt.date);
    const hasNote = Boolean(pt.note && String(pt.note).trim());
    if (hasNote) anyScatterNotes = true;
    const isSel = Boolean(selectedDate && pt.date === selectedDate);
    const dotClasses = ["scatter-dot"];
    if (isOv) dotClasses.push("is-overlap");
    if (hasNote) dotClasses.push("has-note");
    if (isSel) dotClasses.push("is-selected");
    svg.append(
      el("circle", {
        cx: cx.toFixed(1),
        cy: cy.toFixed(1),
        r: isSel ? 7 : isCompact ? 4.8 : 5.5,
        class: dotClasses.join(" "),
      }),
    );

    if (!isCompact) {
      const hit = el("circle", {
        cx: cx.toFixed(1),
        cy: cy.toFixed(1),
        r: 14,
        class: "scatter-hit",
        tabindex: "0",
        role: "button",
        "aria-label": `${prettyDate(pt.date)}: ${pt.x_display}, ${fmtVal(pt.y, yUnit, isScaleY)}`,
      });
      let lastPointerType = "";
      hit.addEventListener("pointerdown", (ev) => {
        lastPointerType = ev.pointerType || "";
      });
      hit.addEventListener("pointerenter", (ev) => {
        if (ev.pointerType === "mouse") showTip(pt, cx, { pin: false });
      });
      hit.addEventListener("focus", () => {
        if (lastPointerType === "touch") return;
        showTip(pt, cx, { pin: false });
      });
      hit.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const isTouch =
          ev.pointerType === "touch" ||
          ev.pointerType === "pen" ||
          window.matchMedia("(pointer: coarse)").matches;
        if (isTouch && pinnedDate !== pt.date) {
          showTip(pt, cx, { pin: true });
          return;
        }
        if (typeof onSelectDate === "function") onSelectDate(pt.date);
        else showTip(pt, cx, { pin: true });
      });
      hit.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          if (typeof onSelectDate === "function") onSelectDate(pt.date);
        } else if (ev.key === "Escape") {
          pinnedDate = "";
          tooltip.hidden = true;
        }
      });
      svg.append(hit);
    }
  });

  if (isCompact) {
    svg.style.cursor = "pointer";
    svg.addEventListener("click", (ev) => {
      const rect = svg.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const sx = ((ev.clientX - rect.left) / rect.width) * width;
      const sy = ((ev.clientY - rect.top) / rect.height) * height;
      let nearest = points[0];
      let best = Infinity;
      for (const pt of points) {
        const dx = xFor(Number(pt.x)) - sx;
        const dy = yFor(Number(pt.y)) - sy;
        const d2 = dx * dx + dy * dy;
        if (d2 < best) {
          best = d2;
          nearest = pt;
        }
      }
      if (pinnedDate === nearest.date && typeof onSelectDate === "function") {
        onSelectDate(nearest.date);
        return;
      }
      showTip(nearest, xFor(Number(nearest.x)), { pin: true });
    });
  } else {
    svg.addEventListener("click", () => {
      pinnedDate = "";
      tooltip.hidden = true;
    });
  }
  stage.addEventListener("pointerleave", (ev) => {
    if (ev.pointerType === "mouse" && !pinnedDate) tooltip.hidden = true;
  });
  stage.append(svg, tooltip);
  container.append(stage);

  const legend = document.createElement("div");
  legend.className = "chart-legend";
  const l1 = document.createElement("span");
  l1.className = "legend-item";
  const sw1 = document.createElement("span");
  sw1.className = "legend-swatch swatch-continuous";
  l1.append(sw1, document.createTextNode(`${points.length} paired days`));
  legend.append(l1);
  if (split?.cutoff_label) {
    const l2 = document.createElement("span");
    l2.className = "legend-item";
    const sw2 = document.createElement("span");
    sw2.className = "legend-swatch swatch-ma7";
    l2.append(sw2, document.createTextNode(`Split at ${split.cutoff_label}`));
    legend.append(l2);
  }
  if (anyScatterNotes) {
    const l3 = document.createElement("span");
    l3.className = "legend-item";
    const sw3 = document.createElement("span");
    sw3.className = "legend-swatch swatch-note-ring";
    l3.append(sw3, document.createTextNode("Field note"));
    legend.append(l3);
  }
  if (exp.impact?.pearson_r != null) {
    const rEl = document.createElement("span");
    rEl.className = "muted tiny num";
    rEl.style.marginInlineStart = "auto";
    rEl.textContent = `r = ${exp.impact.pearson_r >= 0 ? "+" : ""}${exp.impact.pearson_r.toFixed(2)}`;
    legend.append(rEl);
  }
  container.append(legend);
}

/**
 * Renders a 780px SVG chart for per-session (multiple×/day) Variable -> Outcome experiments.
 * - mode="compare" (default): With vs Without mean bars + individual jittered session dots.
 * - mode="timeline": chronological session dots colored by With vs Without.
 */
export function renderSessionCompareChart(
  container,
  exp,
  outcomeSpec,
  { mode = "compare", onSelectSession = null } = {},
) {
  container.replaceChildren();
  const ss = exp?.impact?.session_stats;
  const sessions = Array.isArray(ss?.sessions) ? ss.sessions : [];
  if (!sessions.length) {
    const empty = document.createElement("p");
    empty.className = "muted small-note";
    empty.textContent = "Log a few sessions With and Without this variable to see your comparison chart.";
    container.append(empty);
    return;
  }

  const isScale = outcomeSpec?.type === "scale_1_3";
  const unit = String(outcomeSpec?.unit || "").trim();
  const vals = sessions.map((s) => Number(s.outcome_num));
  let yMin = 0.7;
  let yMax = 3.3;
  if (!isScale) {
    const rawMin = Math.min(...vals);
    const rawMax = Math.max(...vals);
    const span = Math.max(rawMax - rawMin, 2);
    yMin = Math.max(0, Math.floor((rawMin - span * 0.18) * 2) / 2);
    yMax = Math.ceil((rawMax + span * 0.18) * 2) / 2;
  }

  const stage = document.createElement("div");
  stage.className = "chart-stage";
  const { isCompact, width, height, padL, padR, padT, innerW, innerH } = chartDimensions(container, {
    desktopW: 780,
    desktopH: 220,
    compactH: 178,
    desktopPadL: 58,
    compactPadL: 38,
    padT: 22,
    padB: 38,
  });
  const yFor = (v) => padT + innerH - ((v - yMin) / Math.max(0.01, yMax - yMin)) * innerH;

  const svg = el("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: isCompact ? "trend-svg is-compact" : "trend-svg",
    role: "img",
    "aria-label": `${exp.title} ${mode === "timeline" ? "session timeline" : "With vs Without comparison"} chart`,
  });

  const yTicks = isScale ? [1, 2, 3] : [yMin, (yMin + yMax) / 2, yMax];
  for (const lv of yTicks) {
    const y = yFor(lv);
    svg.append(el("line", { x1: padL, y1: y, x2: width - padR, y2: y, class: "chart-grid" }));
    const lbl = isScale
      ? outcomeSpec?.options?.[String(lv)] || String(lv)
      : Number.isInteger(lv)
        ? String(lv)
        : lv.toFixed(1);
    svg.append(el("text", { x: padL - 10, y: y + 4, "text-anchor": "end", class: "chart-axis-label" }, lbl));
  }

  const tooltip = document.createElement("div");
  tooltip.className = "chart-tooltip";
  tooltip.setAttribute("role", "status");
  tooltip.hidden = true;

  const showSessionTip = (s, sx) => {
    tooltip.replaceChildren();
    const head = document.createElement("div");
    head.className = "chart-tooltip-head";
    const dt = document.createElement("strong");
    dt.textContent = `${prettyDate(s.date)}${s.time_label ? ` · ${s.time_label}` : ""}`;
    head.append(dt);
    tooltip.append(head);
    const body = document.createElement("div");
    body.className = "chart-tooltip-metrics num";
    const tag = s.exposure === "without" ? "Without" : "With";
    const vText = isScale
      ? outcomeSpec?.options?.[String(Math.round(s.outcome_num))] || `${s.outcome_num}/3`
      : fmtVal(s.outcome_num, unit, false);
    body.textContent = `${tag} · ${outcomeSpec?.label || "Outcome"}: ${vText}`;
    tooltip.append(body);
    if (s.note) {
      const nEl = document.createElement("div");
      nEl.className = "chart-tooltip-note";
      nEl.textContent = s.note;
      tooltip.append(nEl);
    }
    if (typeof onSelectSession === "function") {
      const foot = document.createElement("div");
      foot.className = "chart-tooltip-foot";
      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "inline-link-btn";
      const lbl = document.createElement("span");
      lbl.textContent = "Edit note";
      openBtn.append(lbl, makeUiIcon("arrow-right"));
      openBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        onSelectSession(s);
      });
      foot.append(openBtn);
      tooltip.append(foot);
    }
    clampTooltipPixels(stage, tooltip, sx, width);
  };

  let pinnedSid = "";
  const compactSessionHits = [];
  const wireSessionHit = (s, cx, cy, dotCls) => {
    const hasNote = Boolean(s.note && String(s.note).trim());
    svg.append(
      el("circle", {
        cx: cx.toFixed(1),
        cy: cy.toFixed(1),
        r: isCompact ? 4.8 : 5.5,
        class: hasNote ? `${dotCls} has-note` : dotCls,
      }),
    );
    if (isCompact) {
      compactSessionHits.push({ s, cx, cy });
      return;
    }
    const hit = el("circle", {
      cx: cx.toFixed(1),
      cy: cy.toFixed(1),
      r: 14,
      class: "scatter-hit",
      tabindex: "0",
      role: "button",
      "aria-label": `${prettyDate(s.date)} ${s.exposure}: ${s.outcome_num}`,
    });
    let lastPointerType = "";
    hit.addEventListener("pointerdown", (ev) => {
      lastPointerType = ev.pointerType || "";
    });
    hit.addEventListener("pointerenter", (ev) => {
      if (ev.pointerType === "mouse") showSessionTip(s, cx);
    });
    hit.addEventListener("focus", () => {
      if (lastPointerType === "touch") return;
      showSessionTip(s, cx);
    });
    hit.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const isTouch =
        ev.pointerType === "touch" ||
        ev.pointerType === "pen" ||
        window.matchMedia("(pointer: coarse)").matches;
      if (isTouch && pinnedSid !== s.id) {
        pinnedSid = s.id;
        showSessionTip(s, cx);
        return;
      }
      if (typeof onSelectSession === "function") onSelectSession(s);
      else showSessionTip(s, cx);
    });
    hit.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        if (typeof onSelectSession === "function") onSelectSession(s);
      } else if (ev.key === "Escape") {
        pinnedSid = "";
        tooltip.hidden = true;
      }
    });
    svg.append(hit);
  };

  if (mode === "timeline") {
    const xForIdx = (idx) =>
      sessions.length <= 1 ? padL + innerW / 2 : padL + (idx / (sessions.length - 1)) * innerW;

    let pathD = "";
    sessions.forEach((s, idx) => {
      pathD += `${idx === 0 ? "M" : "L"}${xForIdx(idx).toFixed(1)},${yFor(s.outcome_num).toFixed(1)} `;
    });
    if (pathD) svg.append(el("path", { d: pathD.trim(), class: "chart-line session-timeline-line" }));

    sessions.forEach((s, idx) => {
      wireSessionHit(
        s,
        xForIdx(idx),
        yFor(s.outcome_num),
        s.exposure === "without" ? "session-dot-without" : "session-dot-with",
      );
    });

    const step = Math.max(1, Math.ceil(sessions.length / (isCompact ? 3 : 6)));
    sessions.forEach((s, idx) => {
      const isEdge = idx === 0 || idx === sessions.length - 1;
      const isTick = idx % step === 0 && sessions.length - 1 - idx >= Math.ceil(step / 2);
      if (isEdge || isTick) {
        const anchor =
          isCompact && idx === 0 ? "start" : isCompact && idx === sessions.length - 1 ? "end" : "middle";
        svg.append(
          el("text", { x: xForIdx(idx), y: height - 10, "text-anchor": anchor, class: "chart-axis-label" }, shortDate(s.date)),
        );
      }
    });
  } else {
    // Side-by-side With vs Without mean bars + deterministic jittered dots
    const groups = [
      {
        key: "with",
        label: `With (${ss.with_n || 0})`,
        avg: ss.with_avg,
        cx: padL + innerW * 0.3,
        items: sessions.filter((s) => s.exposure === "with"),
        barCls: "session-bar-with",
        dotCls: "session-dot-with",
      },
      {
        key: "without",
        label: `Without (${ss.without_n || 0})`,
        avg: ss.without_avg,
        cx: padL + innerW * 0.7,
        items: sessions.filter((s) => s.exposure === "without"),
        barCls: "session-bar-without",
        dotCls: "session-dot-without",
      },
    ];

    const baseLineY = yFor(yMin);
    const barW = isCompact ? 68 : 104;
    for (const grp of groups) {
      if (grp.avg != null) {
        const topY = yFor(grp.avg);
        svg.append(
          el("rect", {
            x: (grp.cx - barW / 2).toFixed(1),
            y: topY.toFixed(1),
            width: barW,
            height: Math.max(4, baseLineY - topY).toFixed(1),
            rx: 6,
            class: grp.barCls,
          }),
        );
        svg.append(
          el("line", {
            x1: (grp.cx - barW / 2 - 8).toFixed(1),
            y1: topY.toFixed(1),
            x2: (grp.cx + barW / 2 + 8).toFixed(1),
            y2: topY.toFixed(1),
            class: grp.key === "with" ? "session-mean-with" : "session-mean-without",
          }),
        );
        svg.append(
          el(
            "text",
            { x: grp.cx, y: Math.max(padT - 5, topY - 8), "text-anchor": "middle", class: "session-mean-label num" },
            fmtVal(grp.avg, unit, isScale),
          ),
        );
      }

      // Deterministic horizontal jitter so overlapping values fan out neatly
      const byValCount = new Map();
      grp.items.forEach((s) => {
        const k = String(s.outcome_num);
        const slot = byValCount.get(k) || 0;
        byValCount.set(k, slot + 1);
        const dir = slot % 2 === 0 ? 1 : -1;
        const mag = Math.ceil(slot / 2) * 14;
        const dx = Math.max(-44, Math.min(44, dir * mag));
        wireSessionHit(s, grp.cx + dx, yFor(s.outcome_num), grp.dotCls);
      });

      svg.append(
        el("text", { x: grp.cx, y: height - 10, "text-anchor": "middle", class: "chart-axis-label" }, grp.label),
      );
    }
  }

  if (isCompact) {
    svg.style.cursor = "pointer";
    svg.addEventListener("click", (ev) => {
      if (!compactSessionHits.length) return;
      const rect = svg.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const sx = ((ev.clientX - rect.left) / rect.width) * width;
      const sy = ((ev.clientY - rect.top) / rect.height) * height;
      let nearest = compactSessionHits[0];
      let best = Infinity;
      for (const item of compactSessionHits) {
        const dx = item.cx - sx;
        const dy = item.cy - sy;
        const d2 = dx * dx + dy * dy;
        if (d2 < best) {
          best = d2;
          nearest = item;
        }
      }
      if (pinnedSid === nearest.s.id && typeof onSelectSession === "function") {
        onSelectSession(nearest.s);
        return;
      }
      pinnedSid = nearest.s.id;
      showSessionTip(nearest.s, nearest.cx);
    });
  }

  stage.addEventListener("pointerleave", () => {
    tooltip.hidden = true;
  });
  stage.append(svg, tooltip);
  container.append(stage);

  const legend = document.createElement("div");
  legend.className = "chart-legend";
  for (const [cls, txt] of [
    ["swatch-session-with", `With (${ss.with_n || 0})`],
    ["swatch-session-without", `Without (${ss.without_n || 0})`],
  ]) {
    const it = document.createElement("span");
    it.className = "legend-item";
    const sw = document.createElement("span");
    sw.className = `legend-swatch ${cls}`;
    it.append(sw, document.createTextNode(txt));
    legend.append(it);
  }
  container.append(legend);
}
