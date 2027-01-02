/* Interactive, zero-dependency, touch/mouse/keyboard-accessible SVG charts for Health Tracker. */
const SVG_NS = "http://www.w3.org/2000/svg";

// Single module-level active-chart tracker so chart re-renders never leak document listeners
// and focusing/hovering Chart B always dismisses a pinned tooltip on Chart A cleanly.
let _activeChart = null;
/** @type {Map<Element, { stage: Element, syncGuide: (dateStr: string) => void }>} */
const _mountedStages = new Map();

export function syncChartsScrubDate(dateStr) {
  const target = String(dateStr || "").slice(0, 10);
  for (const [container, entry] of _mountedStages.entries()) {
    if (!container.isConnected || !entry.stage.isConnected) {
      _mountedStages.delete(container);
      continue;
    }
    entry.syncGuide(target);
  }
}

if (typeof document !== "undefined") {
  document.addEventListener("pointerdown", (ev) => {
    if (_activeChart && !_activeChart.stage.contains(ev.target)) {
      _activeChart.hide();
    }
  });
}

function svgEl(tag, attrs = {}, text = "") {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(k, String(v));
  }
  if (text) el.textContent = text;
  return el;
}

function shortDate(ds) {
  if (!ds || ds.length < 10) return ds || "";
  return `${ds.slice(5, 7)}/${ds.slice(8, 10)}`;
}

function prettyDate(iso) {
  if (!iso || iso.length < 10) return iso || "";
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

function formatChartVal(val, unit = "") {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  const n = Number(val);
  let txt;
  if (unit === "hrs") txt = Number(n.toFixed(2)).toString();
  else if (unit === "kg" || unit === "lb") txt = n.toFixed(1);
  else if (Number.isInteger(n)) txt = String(n);
  else txt = Number(n.toFixed(1)).toString();
  if (!unit) return txt;
  return unit.startsWith("/") ? `${txt}${unit}` : `${txt} ${unit}`;
}

function niceBarMax(rawMax) {
  const target = Math.max(1, Number(rawMax) * 1.12);
  const stepCandidates = [3, 6, 9, 15, 30, 45, 60, 75, 90, 120, 150, 180, 240, 300, 450, 600, 900];
  for (const c of stepCandidates) {
    if (c >= target) return c;
  }
  return Math.ceil(target / 30) * 30;
}

function markerColorFor(kind) {
  if (kind === "playbook") return "var(--ok)";
  if (kind === "med") return "var(--purple)";
  return "var(--warm)";
}

function markerKindLabel(kind) {
  if (kind === "playbook") return "Linked trial proven";
  if (kind === "med") return "Med change";
  return "Linked trial";
}

function renderEmpty(container, msg) {
  if (_activeChart && container.contains(_activeChart.stage)) {
    _activeChart.hide();
  }
  container.replaceChildren();
  const p = document.createElement("p");
  p.className = "muted chart-empty";
  p.textContent = msg;
  container.append(p);
}

function indexMarkersByDate(markers) {
  const map = new Map();
  for (const mk of markers || []) {
    if (!mk?.date) continue;
    const ds = String(mk.date).slice(0, 10);
    if (!map.has(ds)) map.set(ds, []);
    map.get(ds).push(mk);
  }
  return map;
}

function drawMarkers(svg, dates, markersByDate, xForIdx, padT, plotH) {
  if (!markersByDate.size) return;
  for (let i = 0; i < dates.length; i += 1) {
    const list = markersByDate.get(dates[i]);
    if (!list || !list.length) continue;
    const x = xForIdx(i);
    // Draw a subtle vertical dashed line for the primary marker on this date
    const primaryColor = markerColorFor(list[0].kind);
    svg.append(
      svgEl("line", {
        x1: x.toFixed(1),
        x2: x.toFixed(1),
        y1: padT,
        y2: padT + plotH,
        stroke: primaryColor,
        "stroke-width": 1.4,
        "stroke-dasharray": "3 3",
        opacity: "0.75",
        class: "chart-marker-line",
      }),
    );
    // Stack colored marker dots near top if multiple events share a date
    list.slice(0, 3).forEach((mk, offset) => {
      svg.append(
        svgEl("circle", {
          cx: x.toFixed(1),
          cy: padT + 4 + offset * 7,
          r: 3.8,
          fill: markerColorFor(mk.kind),
          stroke: "var(--surface)",
          "stroke-width": 1,
          class: "chart-marker-dot",
        }),
      );
    });
  }
}

function drawPhaseHighlight(svg, dates, highlightRange, xForIdx, padT, plotH) {
  if (!Array.isArray(highlightRange) || highlightRange.length < 2 || !dates.length) return;
  const [rawStart, rawEnd] = highlightRange;
  const startStr = String(rawStart || "").slice(0, 10);
  const endStr = String(rawEnd || "").slice(0, 10);
  if (!startStr || !endStr || startStr > endStr) return;

  let startIdx = -1;
  let endIdx = -1;
  for (let i = 0; i < dates.length; i += 1) {
    if (dates[i] >= startStr && dates[i] <= endStr) {
      if (startIdx === -1) startIdx = i;
      endIdx = i;
    }
  }
  if (startIdx === -1 || endIdx === -1) return;
  const x1 = xForIdx(startIdx);
  const x2 = xForIdx(endIdx);
  const step = dates.length > 1 ? Math.abs(xForIdx(1) - xForIdx(0)) : 18;
  const rectX = startIdx === endIdx ? Math.max(0, x1 - step / 2) : x1;
  const rectW = Math.max(4, startIdx === endIdx ? step : x2 - x1);
  svg.append(
    svgEl("rect", {
      x: rectX.toFixed(1),
      y: padT.toFixed(1),
      width: rectW.toFixed(1),
      height: plotH.toFixed(1),
      rx: 2,
      fill: "var(--accent)",
      opacity: "0.11",
      class: "chart-phase-shade",
    }),
  );
}

function attachInteractiveStage({
  container,
  svg,
  width,
  height,
  padL,
  padR,
  padT,
  padB,
  dates,
  xForIdx,
  markersByDate,
  targetLine,
  unit,
  buildRowsForIdx,
  scrubDate = "",
  onScrub = null,
}) {
  const stage = document.createElement("div");
  stage.className = "chart-stage";

  const guideLine = svgEl("line", {
    x1: padL,
    x2: padL,
    y1: padT - 4,
    y2: height - padB,
    class: "chart-active-guide",
    visibility: "hidden",
  });
  svg.append(guideLine);

  const tooltip = document.createElement("div");
  tooltip.className = "chart-tooltip";
  tooltip.setAttribute("role", "status");
  tooltip.hidden = true;

  let pinnedIdx = -1;

  const syncGuide = (ds) => {
    if (!ds) {
      if (pinnedIdx === -1 && tooltip.hidden) {
        guideLine.setAttribute("visibility", "hidden");
      }
      return;
    }
    const idx = dates.indexOf(ds);
    if (idx === -1) {
      if (pinnedIdx === -1 && tooltip.hidden) {
        guideLine.setAttribute("visibility", "hidden");
      }
      return;
    }
    const x = xForIdx(idx);
    guideLine.setAttribute("x1", x.toFixed(1));
    guideLine.setAttribute("x2", x.toFixed(1));
    guideLine.setAttribute("visibility", "visible");
  };

  if (scrubDate) {
    syncGuide(String(scrubDate).slice(0, 10));
  }

  const hideTooltip = ({ clearScrub = true } = {}) => {
    pinnedIdx = -1;
    tooltip.hidden = true;
    guideLine.setAttribute("visibility", "hidden");
    if (_activeChart?.stage === stage) {
      _activeChart = null;
    }
    if (clearScrub && typeof onScrub === "function") {
      onScrub("", { pinned: false });
    }
  };

  const showTooltipFor = (idx, { pin = false } = {}) => {
    const ds = dates[idx];
    if (!ds) return;
    if (_activeChart && _activeChart.stage !== stage) {
      _activeChart.hide({ clearScrub: false });
    }
    if (pin) pinnedIdx = idx;

    const x = xForIdx(idx);
    guideLine.setAttribute("x1", x.toFixed(1));
    guideLine.setAttribute("x2", x.toFixed(1));
    guideLine.setAttribute("visibility", "visible");
    if (typeof onScrub === "function") {
      onScrub(ds, { pinned: pin });
    }

    const rows = buildRowsForIdx(idx);
    const dayMarkers = markersByDate.get(ds) || [];

    tooltip.replaceChildren();
    const head = document.createElement("div");
    head.className = "chart-tooltip-head";
    const dateStrong = document.createElement("strong");
    dateStrong.textContent = prettyDate(ds);
    const isoSub = document.createElement("span");
    isoSub.className = "chart-tooltip-iso num";
    isoSub.textContent = ds;
    head.append(dateStrong, isoSub);
    tooltip.append(head);

    if (rows.length) {
      const listEl = document.createElement("div");
      listEl.className = "chart-tooltip-rows num";
      for (const r of rows) {
        const rowEl = document.createElement("div");
        rowEl.className = "chart-tooltip-row";
        const sw = document.createElement("span");
        sw.className = "chart-tooltip-swatch";
        sw.style.background = r.color;
        const lbl = document.createElement("span");
        lbl.className = "chart-tooltip-label";
        lbl.textContent = r.label;
        const val = document.createElement("strong");
        val.className = "chart-tooltip-val";
        val.textContent = r.text;
        rowEl.append(sw, lbl, val);
        listEl.append(rowEl);
      }
      tooltip.append(listEl);
    }

    if (targetLine !== null && targetLine !== undefined) {
      const goalEl = document.createElement("div");
      goalEl.className = "chart-tooltip-goal num";
      goalEl.textContent = `Goal: ${formatChartVal(targetLine, unit)}`;
      tooltip.append(goalEl);
    }

    if (dayMarkers.length) {
      const mkBox = document.createElement("div");
      mkBox.className = "chart-tooltip-markers";
      for (const mk of dayMarkers) {
        const mkRow = document.createElement("div");
        mkRow.className = "chart-tooltip-marker";
        const dot = document.createElement("span");
        dot.className = "chart-tooltip-swatch";
        dot.style.background = markerColorFor(mk.kind);
        const txt = document.createElement("span");
        txt.textContent = `${markerKindLabel(mk.kind)}: ${mk.label}`;
        mkRow.append(dot, txt);
        mkBox.append(mkRow);
      }
      tooltip.append(mkBox);
    }

    // Unhide first so offsetWidth reflects real rendered width, then clamp strictly inside stage bounds
    tooltip.hidden = false;
    const stageW = stage.clientWidth || width;
    const tipW = tooltip.offsetWidth || 190;
    const anchorX = (x / width) * stageW;
    const maxLeft = Math.max(4, stageW - tipW - 4);
    const clampedLeft = Math.max(4, Math.min(maxLeft, anchorX - tipW / 2));
    tooltip.style.left = `${Math.round(clampedLeft)}px`;

    _activeChart = { stage, hide: hideTooltip };
  };

  // Interactive hit columns per date on fine pointers; single container-level drag scrub on coarse pointers
  const isCoarsePointer =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(pointer: coarse)").matches;
  const plotW = width - padL - padR;
  const colW = dates.length <= 1 ? plotW : plotW / (dates.length - 1);
  const validIndices = [];
  for (let idx = 0; idx < dates.length; idx += 1) {
    const rows = buildRowsForIdx(idx);
    const dayMarkers = markersByDate.get(dates[idx]) || [];
    if (rows.length || dayMarkers.length) validIndices.push(idx);
  }

  let mobileHint = null;
  if (isCoarsePointer) {
    svg.setAttribute("tabindex", "0");
    svg.classList.add("chart-scrub-canvas");
    let scrubbing = false;
    let cursorPos = validIndices.length ? validIndices.length - 1 : -1;

    const nearestValidIdx = (clientX) => {
      if (!validIndices.length) return -1;
      const rect = svg.getBoundingClientRect();
      if (!rect.width) return validIndices[validIndices.length - 1];
      const svgX = ((clientX - rect.left) / rect.width) * width;
      let best = validIndices[0];
      let bestDist = Math.abs(xForIdx(best) - svgX);
      for (let i = 1; i < validIndices.length; i += 1) {
        const cand = validIndices[i];
        const dist = Math.abs(xForIdx(cand) - svgX);
        if (dist < bestDist) {
          best = cand;
          bestDist = dist;
        }
      }
      return best;
    };

    const scrubFromClientX = (clientX) => {
      const idx = nearestValidIdx(clientX);
      if (idx < 0) return;
      cursorPos = validIndices.indexOf(idx);
      showTooltipFor(idx, { pin: true });
    };

    svg.addEventListener("pointerdown", (ev) => {
      scrubbing = true;
      ev.stopPropagation();
      scrubFromClientX(ev.clientX);
    });
    svg.addEventListener("pointermove", (ev) => {
      if (!scrubbing) return;
      scrubFromClientX(ev.clientX);
    });
    svg.addEventListener("pointerup", () => {
      scrubbing = false;
    });
    svg.addEventListener("pointercancel", () => {
      scrubbing = false;
    });
    svg.addEventListener("keydown", (ev) => {
      if (!validIndices.length) return;
      if (ev.key === "ArrowRight") {
        ev.preventDefault();
        cursorPos = Math.min(validIndices.length - 1, cursorPos + 1);
        showTooltipFor(validIndices[cursorPos], { pin: true });
      } else if (ev.key === "ArrowLeft") {
        ev.preventDefault();
        cursorPos = Math.max(0, cursorPos - 1);
        showTooltipFor(validIndices[cursorPos], { pin: true });
      } else if (ev.key === "Escape") {
        ev.preventDefault();
        hideTooltip();
      }
    });

    mobileHint = document.createElement("div");
    mobileHint.className = "chart-mobile-hint muted";
    mobileHint.textContent = "Drag across chart to inspect daily vitals";
  } else {
    const hitLayer = svgEl("g", { class: "chart-hit-layer" });
    const hitNodes = [];
    let lastPointerType = "";

    for (const idx of validIndices) {
      const rows = buildRowsForIdx(idx);
      const dayMarkers = markersByDate.get(dates[idx]) || [];

      const x = xForIdx(idx);
      const half = Math.max(7, Math.min(22, colW / 2));
      const rectX = Math.max(padL - 4, x - half);
      const rectW = Math.min(width - padR + 4 - rectX, half * 2);

      const ariaParts = [prettyDate(dates[idx])];
      for (const r of rows) ariaParts.push(`${r.label} ${r.text}`);
      for (const mk of dayMarkers) ariaParts.push(`${markerKindLabel(mk.kind)}: ${mk.label}`);

      const hit = svgEl("rect", {
        x: rectX.toFixed(1),
        y: (padT - 4).toFixed(1),
        width: Math.max(10, rectW).toFixed(1),
        height: (height - padT - padB + 8).toFixed(1),
        class: "chart-hit-col",
        tabindex: "0",
        role: "button",
        "aria-label": ariaParts.join(", "),
      });

      const nodePos = hitNodes.length;
      hitNodes.push(hit);

      hit.addEventListener("pointerdown", (ev) => {
        lastPointerType = ev.pointerType || "";
      });
      hit.addEventListener("pointerenter", (ev) => {
        if (ev.pointerType === "mouse" && pinnedIdx === -1) {
          showTooltipFor(idx, { pin: false });
        }
      });
      hit.addEventListener("focus", () => {
        if (lastPointerType === "touch") return;
        showTooltipFor(idx, { pin: false });
      });
      hit.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (pinnedIdx === idx) {
          hideTooltip();
        } else {
          showTooltipFor(idx, { pin: true });
        }
      });
      hit.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          if (pinnedIdx === idx) hideTooltip();
          else showTooltipFor(idx, { pin: true });
        } else if (ev.key === "Escape") {
          ev.preventDefault();
          hideTooltip();
        } else if (ev.key === "ArrowRight" && nodePos + 1 < hitNodes.length) {
          ev.preventDefault();
          hitNodes[nodePos + 1].focus();
        } else if (ev.key === "ArrowLeft" && nodePos > 0) {
          ev.preventDefault();
          hitNodes[nodePos - 1].focus();
        }
      });

      hitLayer.append(hit);
    }
    svg.append(hitLayer);
    svg.addEventListener("click", () => {
      hideTooltip();
    });
  }

  stage.addEventListener("pointerleave", (ev) => {
    if (ev.pointerType === "mouse" && pinnedIdx === -1) {
      hideTooltip();
    }
  });
  stage.addEventListener("focusout", (ev) => {
    const rel = ev.relatedTarget instanceof Node ? ev.relatedTarget : null;
    if ((!rel || !stage.contains(rel)) && pinnedIdx === -1) {
      hideTooltip();
    }
  });

  if (_activeChart && container.contains(_activeChart.stage)) {
    _activeChart.hide({ clearScrub: false });
  }
  stage.append(svg, tooltip);
  if (mobileHint) stage.append(mobileHint);
  container.replaceChildren(stage);
  _mountedStages.set(container, { stage, syncGuide });
}

export function renderLineChart(container, series, config) {
  const {
    lines = [],
    markers = [],
    highlightRange = null,
    scrubDate = "",
    onScrub = null,
    targetLine = null,
    unit = "",
    emptyText = "Not enough data yet.",
    height = 210,
    yMin = null,
    yMax = null,
    rightYMin = null,
    rightYMax = null,
    leftAxisLabel = "",
    rightAxisLabel = "",
  } = config;

  const dates = series.map((d) => d.date);
  const leftVals = [];
  const rightVals = [];
  for (const ln of lines) {
    const bucket = ln.axis === "right" ? rightVals : leftVals;
    for (const d of series) {
      const v = d[ln.key];
      if (v !== null && v !== undefined && !Number.isNaN(Number(v))) {
        bucket.push(Number(v));
      }
    }
  }
  const hasLeft = leftVals.length > 0;
  const hasRight = rightVals.length > 0;
  if (!hasLeft && !hasRight) {
    renderEmpty(container, emptyText);
    return;
  }

  // If only right-axis lines have data, promote them to the primary left axis cleanly
  const useDualAxis = hasLeft && hasRight;
  const primaryVals = hasLeft ? [...leftVals] : [...rightVals];
  if (hasLeft && targetLine !== null && targetLine !== undefined) {
    primaryVals.push(Number(targetLine));
  }

  const computeBounds = (vals, fixedMin, fixedMax) => {
    let lo = fixedMin !== null && fixedMin !== undefined ? Number(fixedMin) : Math.min(...vals);
    let hi = fixedMax !== null && fixedMax !== undefined ? Number(fixedMax) : Math.max(...vals);
    if (lo === hi) {
      lo -= 2;
      hi += 2;
    } else if (fixedMin === null && fixedMax === null) {
      const pad = (hi - lo) * 0.14;
      lo -= pad;
      hi += pad;
    }
    return [lo, hi];
  };

  const [minV, maxV] = computeBounds(
    primaryVals,
    hasLeft ? yMin : rightYMin,
    hasLeft ? yMax : rightYMax,
  );
  const [rMinV, rMaxV] = useDualAxis ? computeBounds(rightVals, rightYMin, rightYMax) : [minV, maxV];

  const hasTarget = hasLeft && targetLine !== null && targetLine !== undefined;
  const resolvedLeftAxisLabel = hasLeft ? leftAxisLabel : rightAxisLabel;
  const resolvedRightAxisLabel = useDualAxis ? rightAxisLabel : "";
  const hasTopChrome = Boolean(hasTarget || resolvedLeftAxisLabel || resolvedRightAxisLabel);

  const width = 560;
  const padL = 44;
  const padR = useDualAxis ? 42 : 16;
  const padT = hasTopChrome ? 28 : 16;
  const padB = 28;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const xForIdx = (i) => padL + (dates.length <= 1 ? plotW / 2 : (i / (dates.length - 1)) * plotW);
  const yForLeft = (v) => padT + plotH - ((v - minV) / (maxV - minV)) * plotH;
  const yForRight = (v) => padT + plotH - ((v - rMinV) / (rMaxV - rMinV)) * plotH;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "chart-svg",
    role: "img",
    "aria-label": config.ariaLabel || "Trend chart",
  });

  drawPhaseHighlight(svg, dates, highlightRange, xForIdx, padT, plotH);

  // Grid lines (exact integer ticks for small integer scales like 1-3 or 1-5, else 4 ticks)
  const leftUnit = hasLeft ? unit : (lines.find((l) => l.axis === "right")?.unit || unit);
  const isLeftIntScale =
    Number.isInteger(minV) && Number.isInteger(maxV) && maxV > minV && maxV - minV <= 5;
  const isRightIntScale =
    useDualAxis &&
    Number.isInteger(rMinV) &&
    Number.isInteger(rMaxV) &&
    rMaxV > rMinV &&
    rMaxV - rMinV <= 5;
  const tickSteps = isLeftIntScale
    ? maxV - minV
    : isRightIntScale
      ? rMaxV - rMinV
      : 3;
  const leftDecimals = isLeftIntScale ? 0 : leftUnit === "hrs" || leftUnit === "/5" ? 1 : 0;
  const rightLine = lines.find((l) => l.axis === "right");
  const rightDecimals = isRightIntScale ? 0 : rightLine?.unit === "/5" || rightLine?.unit === "hrs" ? 1 : 0;

  if (resolvedLeftAxisLabel) {
    svg.append(
      svgEl(
        "text",
        { x: padL, y: 12, "text-anchor": "start", class: "chart-axis-title" },
        resolvedLeftAxisLabel,
      ),
    );
  }
  if (resolvedRightAxisLabel) {
    svg.append(
      svgEl(
        "text",
        {
          x: width - padR,
          y: 12,
          "text-anchor": "end",
          class: "chart-axis-title",
          fill: rightLine?.color || "var(--purple)",
        },
        resolvedRightAxisLabel,
      ),
    );
  }

  for (let t = 0; t <= tickSteps; t += 1) {
    const frac = t / tickSteps;
    const val = minV + (maxV - minV) * (1 - frac);
    const y = padT + plotH * frac;
    svg.append(
      svgEl("line", {
        x1: padL,
        x2: width - padR,
        y1: y,
        y2: y,
        stroke: "var(--border)",
        "stroke-width": 1,
        opacity: "0.7",
      }),
    );
    svg.append(
      svgEl(
        "text",
        { x: padL - 6, y: y + 4, "text-anchor": "end", class: "chart-tick" },
        `${Number(val.toFixed(leftDecimals))}`,
      ),
    );
    if (useDualAxis) {
      const rVal = rMinV + (rMaxV - rMinV) * (1 - frac);
      svg.append(
        svgEl(
          "text",
          {
            x: width - padR + 6,
            y: y + 4,
            "text-anchor": "start",
            class: "chart-tick",
            fill: rightLine?.color || "var(--purple)",
          },
          `${Number(rVal.toFixed(rightDecimals))}`,
        ),
      );
    }
  }

  // Optional target line (dashed line across plot + collision-free pill badge in the top margin)
  let targetPillEl = null;
  if (hasTarget) {
    const ty = yForLeft(Number(targetLine));
    svg.append(
      svgEl("line", {
        x1: padL,
        x2: width - padR,
        y1: ty,
        y2: ty,
        stroke: "var(--ok)",
        "stroke-width": 1.25,
        "stroke-dasharray": "5 4",
        opacity: "0.85",
      }),
    );
    const goalText = `Goal ${formatChartVal(targetLine, unit)}`;
    const pillW = Math.max(76, Math.round(goalText.length * 6.3 + 26));
    const pillH = 18;
    const pillX = width - padR - pillW;
    const pillY = 3;
    targetPillEl = svgEl("g", { class: "chart-goal-pill" });
    targetPillEl.append(
      svgEl("rect", {
        x: pillX.toFixed(1),
        y: pillY,
        width: pillW,
        height: pillH,
        rx: 5,
        class: "chart-goal-pill-bg",
      }),
    );
    targetPillEl.append(
      svgEl("line", {
        x1: (pillX + 7).toFixed(1),
        x2: (pillX + 18).toFixed(1),
        y1: (pillY + pillH / 2).toFixed(1),
        y2: (pillY + pillH / 2).toFixed(1),
        stroke: "var(--ok)",
        "stroke-width": 1.5,
        "stroke-dasharray": "3 2",
      }),
    );
    targetPillEl.append(
      svgEl(
        "text",
        {
          x: (pillX + 22).toFixed(1),
          y: (pillY + 12.5).toFixed(1),
          "text-anchor": "start",
          class: "chart-tick chart-goal-label",
        },
        goalText,
      ),
    );
  }

  const markersByDate = indexMarkersByDate(markers);
  drawMarkers(svg, dates, markersByDate, xForIdx, padT, plotH);

  // Render bar-styled background series first so foreground lines never tangle with them
  const barSeries = lines.filter((ln) => ln.style === "bar");
  const lineSeries = lines.filter((ln) => ln.style !== "bar");
  const colSpan = dates.length > 1 ? plotW / (dates.length - 1) : plotW;
  const barW = Math.max(5, Math.min(18, colSpan * 0.56));
  const baselineY = padT + plotH;

  for (const ln of barSeries) {
    const yFn = useDualAxis && ln.axis === "right" ? yForRight : yForLeft;
    for (let i = 0; i < series.length; i += 1) {
      const raw = series[i][ln.key];
      if (raw === null || raw === undefined || Number.isNaN(Number(raw))) continue;
      const x = xForIdx(i);
      const y = yFn(Number(raw));
      const h = Math.max(4, baselineY - y);
      svg.append(
        svgEl("rect", {
          x: (x - barW / 2).toFixed(1),
          y: (baselineY - h).toFixed(1),
          width: barW.toFixed(1),
          height: h.toFixed(1),
          rx: 3,
          fill: ln.color,
          opacity: String(ln.fillOpacity ?? 0.2),
        }),
      );
      svg.append(
        svgEl("line", {
          x1: (x - barW / 2 + 1).toFixed(1),
          x2: (x + barW / 2 - 1).toFixed(1),
          y1: (baselineY - h).toFixed(1),
          y2: (baselineY - h).toFixed(1),
          stroke: ln.color,
          "stroke-width": 2,
          "stroke-linecap": "round",
          opacity: "0.75",
        }),
      );
    }
  }

  // Series lines & points
  for (const ln of lineSeries) {
    const yFn = useDualAxis && ln.axis === "right" ? yForRight : yForLeft;
    const pts = [];
    for (let i = 0; i < series.length; i += 1) {
      const raw = series[i][ln.key];
      if (raw === null || raw === undefined || Number.isNaN(Number(raw))) continue;
      pts.push({ i, x: xForIdx(i), y: yFn(Number(raw)), val: Number(raw), date: series[i].date });
    }
    if (pts.length >= 2) {
      const dPath = pts.map((p, idx) => `${idx === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
      svg.append(
        svgEl("path", {
          d: dPath,
          fill: "none",
          stroke: ln.color,
          "stroke-width": ln.width || 2.2,
          "stroke-dasharray": ln.dashed ? "5 3" : "",
          "stroke-linecap": "round",
          "stroke-linejoin": "round",
          opacity: ln.opacity != null ? String(ln.opacity) : "1",
        }),
      );
    }
    if (!ln.hidePoints) {
      for (const p of pts) {
        svg.append(
          svgEl("circle", {
            cx: p.x.toFixed(1),
            cy: p.y.toFixed(1),
            r: ln.pointRadius || 3.2,
            fill: ln.color,
            stroke: "var(--surface)",
            "stroke-width": 1.2,
            opacity: ln.opacity != null ? String(ln.opacity) : "1",
          }),
        );
      }
    }
  }

  if (targetPillEl) svg.append(targetPillEl);

  // X-axis date ticks (~5 labels)
  const tickCount = Math.min(5, dates.length);
  for (let k = 0; k < tickCount; k += 1) {
    const idx = tickCount === 1 ? 0 : Math.round((k * (dates.length - 1)) / (tickCount - 1));
    svg.append(
      svgEl(
        "text",
        { x: xForIdx(idx), y: height - 6, "text-anchor": "middle", class: "chart-tick" },
        shortDate(dates[idx]),
      ),
    );
  }

  attachInteractiveStage({
    container,
    svg,
    width,
    height,
    padL,
    padR,
    padT,
    padB,
    dates,
    xForIdx,
    markersByDate,
    targetLine: hasLeft ? targetLine : null,
    unit,
    scrubDate,
    onScrub,
    buildRowsForIdx: (idx) => {
      const pt = series[idx];
      const rows = [];
      for (const ln of lines) {
        const raw = pt?.[ln.key];
        if (raw === null || raw === undefined || Number.isNaN(Number(raw))) continue;
        rows.push({
          label: ln.label,
          color: ln.color,
          text: formatChartVal(raw, ln.unit !== undefined ? ln.unit : unit),
        });
      }
      return rows;
    },
  });
}

export function renderBarChart(container, series, config) {
  const {
    key,
    label = "",
    color = "var(--accent)",
    markers = [],
    highlightRange = null,
    scrubDate = "",
    onScrub = null,
    targetLine = null,
    unit = "",
    emptyText = "Not enough data yet.",
    height = 210,
  } = config;

  const vals = series.map((d) => Number(d[key] || 0));
  if (!vals.some((v) => v > 0)) {
    renderEmpty(container, emptyText);
    return;
  }

  const maxV = niceBarMax(Math.max(...vals, targetLine || 0, 1));
  const dates = series.map((d) => d.date);
  const width = 560;
  const padL = 44;
  const padR = 16;
  const padT = 16;
  const padB = 28;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;
  const slotW = plotW / Math.max(1, series.length);
  const barW = Math.max(3, Math.min(20, slotW * 0.68));

  const xForIdx = (i) => padL + slotW * i + slotW / 2;
  const yForVal = (v) => padT + plotH - (v / maxV) * plotH;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "chart-svg",
    role: "img",
    "aria-label": config.ariaLabel || "Bar chart",
  });

  drawPhaseHighlight(svg, dates, highlightRange, xForIdx, padT, plotH);

  for (let t = 0; t <= 3; t += 1) {
    const frac = t / 3;
    const val = maxV * (1 - frac);
    const y = padT + plotH * frac;
    svg.append(
      svgEl("line", {
        x1: padL,
        x2: width - padR,
        y1: y,
        y2: y,
        stroke: "var(--border)",
        "stroke-width": 1,
        opacity: "0.7",
      }),
    );
    svg.append(
      svgEl(
        "text",
        { x: padL - 6, y: y + 4, "text-anchor": "end", class: "chart-tick" },
        `${Math.round(val)}`,
      ),
    );
  }

  if (targetLine !== null && targetLine !== undefined) {
    const ty = yForVal(Number(targetLine));
    svg.append(
      svgEl("line", {
        x1: padL,
        x2: width - padR,
        y1: ty,
        y2: ty,
        stroke: "var(--ok)",
        "stroke-width": 1.2,
        "stroke-dasharray": "5 4",
      }),
    );
  }

  const markersByDate = indexMarkersByDate(markers);
  drawMarkers(svg, dates, markersByDate, xForIdx, padT, plotH);

  for (let i = 0; i < series.length; i += 1) {
    const v = Number(series[i][key] || 0);
    if (v <= 0) continue;
    const h = Math.max(2, (v / maxV) * plotH);
    const x = xForIdx(i) - barW / 2;
    const y = padT + plotH - h;
    svg.append(
      svgEl("rect", {
        x: x.toFixed(1),
        y: y.toFixed(1),
        width: barW.toFixed(1),
        height: h.toFixed(1),
        rx: 3,
        fill: color,
        opacity: "0.88",
      }),
    );
  }

  const tickCount = Math.min(5, dates.length);
  for (let k = 0; k < tickCount; k += 1) {
    const idx = tickCount === 1 ? 0 : Math.round((k * (dates.length - 1)) / (tickCount - 1));
    svg.append(
      svgEl(
        "text",
        { x: xForIdx(idx), y: height - 6, "text-anchor": "middle", class: "chart-tick" },
        shortDate(dates[idx]),
      ),
    );
  }

  attachInteractiveStage({
    container,
    svg,
    width,
    height,
    padL,
    padR,
    padT,
    padB,
    dates,
    xForIdx,
    markersByDate,
    targetLine,
    unit,
    scrubDate,
    onScrub,
    buildRowsForIdx: (idx) => {
      const v = Number(series[idx]?.[key] || 0);
      if (v <= 0) return [];
      return [{ label: label || "Value", color, text: formatChartVal(v, unit) }];
    },
  });
}

export function renderMiniSparkline(
  points,
  {
    refLow = null,
    refHigh = null,
    width = 86,
    height = 24,
    color = "var(--accent)",
    dotColor = "",
    ariaLabel = "Biomarker trend",
  } = {},
) {
  const clean = (points || [])
    .filter((p) => p && p.value !== null && p.value !== undefined && !Number.isNaN(Number(p.value)))
    .map((p) => ({ date: String(p.date || ""), value: Number(p.value) }));
  if (clean.length < 2) return null;

  const vals = clean.map((p) => p.value);
  const allVals = [...vals];
  const hasLow = refLow !== null && refLow !== undefined && refLow !== "" && !Number.isNaN(Number(refLow));
  const hasHigh = refHigh !== null && refHigh !== undefined && refHigh !== "" && !Number.isNaN(Number(refHigh));
  if (hasLow) allVals.push(Number(refLow));
  if (hasHigh) allVals.push(Number(refHigh));

  let minV = Math.min(...allVals);
  let maxV = Math.max(...allVals);
  if (minV === maxV) {
    minV -= 1;
    maxV += 1;
  } else {
    const pad = (maxV - minV) * 0.14;
    minV -= pad;
    maxV += pad;
  }

  const padX = 4;
  const padY = 4;
  const plotW = width - padX * 2;
  const plotH = height - padY * 2;
  const xAt = (i) => padX + (clean.length <= 1 ? plotW / 2 : (i / (clean.length - 1)) * plotW);
  const yAt = (v) => padY + plotH - ((v - minV) / (maxV - minV)) * plotH;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    width,
    height,
    class: "lab-sparkline-svg",
    role: "img",
    "aria-label": ariaLabel,
  });

  if (hasLow || hasHigh) {
    const bandTop = hasHigh ? Math.max(padY, Math.min(padY + plotH, yAt(Number(refHigh)))) : padY;
    const bandBot = hasLow ? Math.max(padY, Math.min(padY + plotH, yAt(Number(refLow)))) : padY + plotH;
    const bandH = Math.max(1.5, bandBot - bandTop);
    svg.append(
      svgEl("rect", {
        x: padX,
        y: bandTop.toFixed(1),
        width: plotW,
        height: bandH.toFixed(1),
        rx: 2,
        fill: "var(--ok)",
        opacity: "0.14",
      }),
    );
  }

  const dPath = clean
    .map((p, idx) => `${idx === 0 ? "M" : "L"}${xAt(idx).toFixed(1)},${yAt(p.value).toFixed(1)}`)
    .join(" ");
  svg.append(
    svgEl("path", {
      d: dPath,
      fill: "none",
      stroke: color,
      "stroke-width": 1.65,
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
    }),
  );

  for (let i = 0; i < clean.length; i += 1) {
    const isLast = i === clean.length - 1;
    svg.append(
      svgEl("circle", {
        cx: xAt(i).toFixed(1),
        cy: yAt(clean[i].value).toFixed(1),
        r: isLast ? 2.9 : 1.7,
        fill: isLast ? dotColor || color : color,
        stroke: isLast ? "var(--surface)" : "none",
        "stroke-width": isLast ? 1 : 0,
      }),
    );
  }

  return svg;
}

function focusInteractiveEl(el) {
  if (el && "focus" in el && typeof el.focus === "function") {
    el.focus();
  }
}

/**
 * HEALTH-2: Interactive, touch/keyboard-accessible objective post-dose timing chart.
 * Strictly plots objective telemetry: BP/Pulse + Symptoms for daytime meds, or
 * Bedtime dosing window -> Next-morning Sleep/Awakenings/HRV for evening/bedtime meds.
 * @param {HTMLElement} container
 * @param {Record<string, any>} timing
 * @param {{ activeBucket?: number, onSelectBucket?: (idx: number) => void }} [opts]
 */
export function renderPostDoseObjectiveChart(container, timing, { activeBucket = 0, onSelectBucket = null } = {}) {
  container.replaceChildren();
  const buckets = Array.isArray(timing?.buckets) ? timing.buckets : [];
  if (!buckets.length || !timing?.visible) {
    return;
  }

  let curIdx = Math.max(0, Math.min(buckets.length - 1, Number(activeBucket) || 0));
  if (!buckets[curIdx]?.n) {
    const firstNonEmpty = buckets.findIndex((b) => Number(b?.n || 0) > 0);
    if (firstNonEmpty >= 0) curIdx = firstNonEmpty;
  }

  const stage = document.createElement("div");
  stage.className = "timing-chart-stage";
  const svgWrap = document.createElement("div");
  svgWrap.className = "timing-svg-wrap";
  const readout = document.createElement("div");
  readout.className = "timing-readout num";
  readout.setAttribute("role", "status");
  readout.setAttribute("aria-live", "polite");

  const isBedtime = timing.mode === "bedtime_sleep";
  const W = 720;
  const H = 194;
  const padL = 52;
  const padR = 20;
  const padT = 24;
  const padB = 44;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const slotW = plotW / Math.max(1, buckets.length);
  const xFor = (i) => padL + slotW * i + slotW / 2;

  const draw = () => {
    svgWrap.replaceChildren();
    const svg = svgEl("svg", {
      viewBox: `0 0 ${W} ${H}`,
      class: "timing-svg",
      role: "img",
      "aria-label": isBedtime
        ? "Bedtime dosing timing versus next-morning sleep duration, awakenings, and HRV"
        : "Post-dose objective blood pressure, pulse, and symptom timing chart",
    });

    if (isBedtime) {
      const sleepVals = buckets.map((b) => b.sleep_hours).filter((v) => v != null && !Number.isNaN(Number(v)));
      const minV = sleepVals.length ? Math.min(5.5, Math.floor((Math.min(...sleepVals) - 0.5) * 2) / 2) : 5.5;
      const maxV = sleepVals.length ? Math.max(8.2, Math.ceil((Math.max(...sleepVals) + 0.5) * 2) / 2) : 8.5;
      const yFor = (v) => padT + plotH - ((v - minV) / Math.max(0.5, maxV - minV)) * plotH;

      const refs = [6, 7, 7.5, 8].filter((r) => r >= minV && r <= maxV);
      for (const ref of refs) {
        const y = yFor(ref);
        const isGoal = ref === 7.5;
        svg.append(
          svgEl("line", {
            x1: padL,
            y1: y.toFixed(1),
            x2: W - padR,
            y2: y.toFixed(1),
            stroke: isGoal ? "var(--ok)" : "var(--border)",
            "stroke-dasharray": isGoal ? "4 3" : "2 4",
            "stroke-width": 1.1,
          }),
        );
        svg.append(
          svgEl(
            "text",
            { x: padL - 8, y: (y + 3.5).toFixed(1), "text-anchor": "end", class: "timing-axis-lbl" },
            `${ref}h`,
          ),
        );
      }

      buckets.forEach((b, i) => {
        const x = xFor(i);
        const isMissed = b.key === "missed";
        const barW = Math.min(52, slotW * 0.42);
        if (b.sleep_hours != null) {
          const topY = yFor(Number(b.sleep_hours));
          const barH = Math.max(4, padT + plotH - topY);
          svg.append(
            svgEl("rect", {
              x: (x - barW / 2).toFixed(1),
              y: topY.toFixed(1),
              width: barW.toFixed(1),
              height: barH.toFixed(1),
              rx: 5,
              fill: isMissed ? "var(--warm)" : "var(--accent)",
              opacity: i === curIdx ? "0.96" : "0.72",
            }),
          );
          const topTxt =
            b.awakenings != null ? `${b.sleep_hours}h · ${b.awakenings} wk` : `${b.sleep_hours}h`;
          svg.append(
            svgEl(
              "text",
              { x: x.toFixed(1), y: Math.max(padT - 4, topY - 7).toFixed(1), "text-anchor": "middle", class: "timing-axis-val" },
              topTxt,
            ),
          );
        } else {
          svg.append(
            svgEl(
              "text",
              { x: x.toFixed(1), y: (padT + plotH / 2).toFixed(1), "text-anchor": "middle", class: "timing-axis-lbl" },
              b.n ? `${b.awakenings ?? "—"} wk` : "—",
            ),
          );
        }
        svg.append(
          svgEl(
            "text",
            { x: x.toFixed(1), y: H - 22, "text-anchor": "middle", class: "timing-axis-val" },
            b.label,
          ),
        );
        const subMeta = b.hrv_ms != null ? `n=${b.n} · HRV ${b.hrv_ms}ms` : `n=${b.n}`;
        svg.append(
          svgEl(
            "text",
            { x: x.toFixed(1), y: H - 8, "text-anchor": "middle", class: "timing-axis-lbl" },
            subMeta,
          ),
        );
      });
    } else {
      const bpVals = [];
      for (const b of buckets) {
        if (b.avg_sys != null) bpVals.push(Number(b.avg_sys));
        if (b.avg_dia != null) bpVals.push(Number(b.avg_dia));
      }

      if (bpVals.length) {
        const minV = Math.min(65, Math.floor((Math.min(...bpVals) - 8) / 5) * 5);
        const maxV = Math.max(140, Math.ceil((Math.max(...bpVals) + 8) / 5) * 5);
        const yFor = (v) => padT + plotH - ((v - minV) / Math.max(10, maxV - minV)) * plotH;

        for (const ref of [130, 120, 80]) {
          if (ref < minV || ref > maxV) continue;
          const y = yFor(ref);
          const isGoal = ref === 120;
          svg.append(
            svgEl("line", {
              x1: padL,
              y1: y.toFixed(1),
              x2: W - padR,
              y2: y.toFixed(1),
              stroke: isGoal ? "var(--ok)" : "var(--border)",
              "stroke-dasharray": isGoal ? "4 3" : "2 4",
              "stroke-width": 1.1,
            }),
          );
          svg.append(
            svgEl(
              "text",
              { x: padL - 8, y: (y + 3.5).toFixed(1), "text-anchor": "end", class: "timing-axis-lbl" },
              String(ref),
            ),
          );
        }

        const sysPts = buckets
          .map((b, i) => (b.avg_sys != null ? { x: xFor(i), y: yFor(Number(b.avg_sys)), v: b.avg_sys } : null))
          .filter(Boolean);
        const diaPts = buckets
          .map((b, i) => (b.avg_dia != null ? { x: xFor(i), y: yFor(Number(b.avg_dia)), v: b.avg_dia } : null))
          .filter(Boolean);

        if (sysPts.length >= 2) {
          const d = sysPts.map((p, idx) => `${idx === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
          svg.append(
            svgEl("path", { d, fill: "none", stroke: "var(--danger)", "stroke-width": 2.3, "stroke-linecap": "round" }),
          );
        }
        if (diaPts.length >= 2) {
          const d = diaPts.map((p, idx) => `${idx === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
          svg.append(
            svgEl("path", { d, fill: "none", stroke: "var(--accent)", "stroke-width": 2.1, "stroke-linecap": "round" }),
          );
        }

        buckets.forEach((b, i) => {
          const x = xFor(i);
          if (b.avg_sys != null) {
            const sy = yFor(Number(b.avg_sys));
            svg.append(
              svgEl("circle", {
                cx: x.toFixed(1),
                cy: sy.toFixed(1),
                r: i === curIdx ? 5.6 : 4.5,
                fill: "var(--danger)",
                stroke: "var(--surface)",
                "stroke-width": 1.4,
              }),
            );
            svg.append(
              svgEl(
                "text",
                { x: x.toFixed(1), y: Math.max(padT + 2, sy - 9).toFixed(1), "text-anchor": "middle", class: "timing-axis-val" },
                String(b.avg_sys),
              ),
            );
          }
          if (b.avg_dia != null) {
            const dy = yFor(Number(b.avg_dia));
            svg.append(
              svgEl("circle", {
                cx: x.toFixed(1),
                cy: dy.toFixed(1),
                r: i === curIdx ? 5.0 : 4.1,
                fill: "var(--surface)",
                stroke: "var(--accent)",
                "stroke-width": 1.8,
              }),
            );
            svg.append(
              svgEl(
                "text",
                { x: x.toFixed(1), y: Math.min(H - padB + 4, dy + 15).toFixed(1), "text-anchor": "middle", class: "timing-axis-lbl" },
                String(b.avg_dia),
              ),
            );
          }
          if (b.symptom_count > 0) {
            svg.append(
              svgEl("polygon", {
                points: `${x},${padT - 12} ${x + 5},${padT - 7} ${x},${padT - 2} ${x - 5},${padT - 7}`,
                fill: "var(--warm)",
              }),
            );
            svg.append(
              svgEl(
                "text",
                { x: (x + 8).toFixed(1), y: padT - 4, class: "timing-axis-lbl", fill: "var(--warm)" },
                `${b.symptom_count} sym`,
              ),
            );
          }
          svg.append(
            svgEl(
              "text",
              { x: x.toFixed(1), y: H - 22, "text-anchor": "middle", class: "timing-axis-val" },
              b.label,
            ),
          );
          svg.append(
            svgEl(
              "text",
              { x: x.toFixed(1), y: H - 8, "text-anchor": "middle", class: "timing-axis-lbl" },
              b.bp_n ? `n=${b.bp_n} BP${b.symptom_count ? ` · ${b.symptom_count} sym` : ""}` : `n=${b.n}`,
            ),
          );
        });
      } else {
        // Symptom-only post-dose clustering (no BP logged for this daytime med)
        const maxSym = Math.max(2, ...buckets.map((b) => Number(b.symptom_count || 0)));
        const yFor = (v) => padT + plotH - (v / maxSym) * plotH;
        buckets.forEach((b, i) => {
          const x = xFor(i);
          const cnt = Number(b.symptom_count || 0);
          const barW = Math.min(48, slotW * 0.4);
          if (cnt > 0) {
            const topY = yFor(cnt);
            svg.append(
              svgEl("rect", {
                x: (x - barW / 2).toFixed(1),
                y: topY.toFixed(1),
                width: barW.toFixed(1),
                height: Math.max(4, padT + plotH - topY).toFixed(1),
                rx: 5,
                fill: "var(--warm)",
                opacity: i === curIdx ? "0.95" : "0.72",
              }),
            );
            svg.append(
              svgEl(
                "text",
                { x: x.toFixed(1), y: (topY - 7).toFixed(1), "text-anchor": "middle", class: "timing-axis-val" },
                `${cnt} sym`,
              ),
            );
          }
          svg.append(
            svgEl(
              "text",
              { x: x.toFixed(1), y: H - 22, "text-anchor": "middle", class: "timing-axis-val" },
              b.label,
            ),
          );
          svg.append(
            svgEl(
              "text",
              { x: x.toFixed(1), y: H - 8, "text-anchor": "middle", class: "timing-axis-lbl" },
              `n=${cnt}`,
            ),
          );
        });
      }
    }

    buckets.forEach((b, i) => {
      const rx = padL + slotW * i;
      const hit = svgEl("rect", {
        class: "timing-bucket-hit",
        x: rx.toFixed(1),
        y: 4,
        width: slotW.toFixed(1),
        height: H - 8,
        rx: 6,
        tabindex: "0",
        role: "button",
        "aria-pressed": String(i === curIdx),
        "aria-label": `Inspect ${b.label} window (${b.n || 0} observations)`,
      });
      const select = () => {
        curIdx = i;
        if (typeof onSelectBucket === "function") onSelectBucket(i);
        draw();
      };
      hit.addEventListener("click", select);
      hit.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          select();
        } else if (ev.key === "ArrowRight" && i + 1 < buckets.length) {
          ev.preventDefault();
          curIdx = i + 1;
          if (typeof onSelectBucket === "function") onSelectBucket(curIdx);
          draw();
          focusInteractiveEl(svgWrap.querySelectorAll(".timing-bucket-hit")[curIdx]);
        } else if (ev.key === "ArrowLeft" && i > 0) {
          ev.preventDefault();
          curIdx = i - 1;
          if (typeof onSelectBucket === "function") onSelectBucket(curIdx);
          draw();
          focusInteractiveEl(svgWrap.querySelectorAll(".timing-bucket-hit")[curIdx]);
        }
      });
      svg.append(hit);
    });

    svgWrap.append(svg);

    const cur = buckets[curIdx] || buckets[0];
    readout.replaceChildren();
    const leftSpan = document.createElement("span");
    const rightSpan = document.createElement("span");
    rightSpan.className = "muted";

    if (isBedtime) {
      const strong = document.createElement("strong");
      strong.textContent = `${cur.label} (n=${cur.n || 0}): `;
      const bits = [];
      if (cur.sleep_hours != null) bits.push(`${cur.sleep_hours}h sleep`);
      if (cur.awakenings != null) bits.push(`${cur.awakenings} wakeups/nt`);
      if (cur.hrv_ms != null) bits.push(`HRV ${cur.hrv_ms} ms`);
      if (cur.resting_hr != null) bits.push(`RHR ${cur.resting_hr} bpm`);
      leftSpan.append(strong, document.createTextNode(bits.length ? bits.join(" · ") : "No sleep logs in this window"));
      rightSpan.textContent = cur.symptom_count
        ? `Next-AM symptoms: ${(cur.top_symptoms || []).join(", ") || `${cur.symptom_count} logged`}`
        : cur.n < 4 && cur.n > 0
          ? "Small sample (n<4)"
          : "Next-morning (+1d) objective sleep recovery";
    } else {
      const strong = document.createElement("strong");
      strong.textContent = `${cur.label} post-dose (n=${cur.n || 0}): `;
      const bits = [];
      if (cur.avg_sys != null && cur.avg_dia != null) {
        bits.push(`Avg BP ${cur.avg_sys}/${cur.avg_dia} mmHg (n=${cur.bp_n})`);
      }
      if (cur.avg_pulse != null) bits.push(`Pulse ${cur.avg_pulse} bpm`);
      leftSpan.append(strong, document.createTextNode(bits.length ? bits.join(" · ") : "No BP readings in this window"));
      rightSpan.textContent = cur.symptom_count
        ? `Symptoms (${cur.symptom_count}): ${(cur.top_symptoms || []).join(", ")}`
        : "0 symptoms logged in this window";
    }
    readout.append(leftSpan, rightSpan);
  };

  stage.append(svgWrap, readout);
  container.append(stage);
  draw();
}

/**
 * HEALTH-3: Printable Powsner-Tufte Visual Clinical Flowsheet SVG.
 * Synchronizes up to 4 auto-pruned monochrome-laser-safe lanes:
 *   Lane 1: Blood Pressure (solid Systolic dots, hollow Diastolic rings, 120/80 band, AHA 130 dashed rule)
 *   Lane 2: Sleep Duration (goal line) and/or Weight 7d MA sparkline
 *   Lane 3: Stacked horizontal MAR Medication Adherence rails + continuous vertical cross-lane Titration pins
 *   Lane 4: Lab Draw diamonds with concise callouts + discrete symptom ticks
 * @param {HTMLElement} container
 * @param {Record<string, any>} flowsheet
 * @param {{ profile?: Record<string, any>, scrubDate?: string, onScrub?: (ds: string) => void }} [opts]
 */
export function renderDoctorFlowsheetSvg(container, flowsheet, { profile = {}, scrubDate = "", onScrub = null } = {}) {
  container.replaceChildren();
  const points = Array.isArray(flowsheet?.points) ? flowsheet.points : [];
  const lanes = flowsheet?.lanes || {};
  const hasBp = Boolean(lanes.bp);
  const hasSleep = Boolean(lanes.sleep);
  const hasWeight = Boolean(lanes.weight);
  const hasSleepWeight = hasSleep || hasWeight;
  const medRails = Array.isArray(flowsheet?.med_rails) ? flowsheet.med_rails : [];
  const hasMeds = Boolean(lanes.meds && medRails.length);
  const labMarkers = Array.isArray(flowsheet?.lab_markers) ? flowsheet.lab_markers : [];
  const milestones = Array.isArray(flowsheet?.milestones) ? flowsheet.milestones : [];
  const hasLabsOrSyms = Boolean(lanes.labs_or_symptoms);

  if (!points.length || (!hasBp && !hasSleepWeight && !hasMeds && !hasLabsOrSyms)) {
    const empty = document.createElement("p");
    empty.className = "muted tiny";
    empty.textContent = "Log blood pressure, sleep, weight, medications, or labs to populate the visual flowsheet.";
    container.append(empty);
    return;
  }

  const metricUnits = Boolean(profile && profile.units === "metric");
  const lbToUnit = (v) => (v == null ? null : metricUnits ? Number((Number(v) / 2.20462).toFixed(1)) : Number(v));
  const weightUnit = metricUnits ? "kg" : "lb";

  const dates = points.map((p) => p.date);
  let activeIdx = scrubDate ? dates.indexOf(scrubDate) : -1;
  if (activeIdx < 0) {
    // Default scrub highlight to latest milestone, else latest day with a reading
    const lastMs = milestones.length ? dates.indexOf(milestones[milestones.length - 1].date) : -1;
    if (lastMs >= 0) {
      activeIdx = lastMs;
    } else {
      for (let i = points.length - 1; i >= 0; i -= 1) {
        const p = points[i];
        if (p.bp_sys != null || p.sleep_hours != null || p.weight_lb != null || p.symptom_count > 0) {
          activeIdx = i;
          break;
        }
      }
      if (activeIdx < 0) activeIdx = points.length - 1;
    }
  }

  const W = 740;
  const padL = 136;
  const padR = hasSleep && hasWeight ? 38 : 16;
  const plotW = W - padL - padR;
  const colW = plotW / Math.max(1, points.length);
  const xFor = (i) => padL + ((i + 0.5) / Math.max(1, points.length)) * plotW;

  // Auto-prune empty lanes and calculate exact compact vertical geometry
  let cursorY = milestones.length ? 30 : 16;
  const topPlotY = cursorY;

  let bpTop = 0;
  let bpBot = 0;
  if (hasBp) {
    bpTop = cursorY;
    bpBot = cursorY + 68;
    cursorY = bpBot + 16;
  }

  let swTop = 0;
  let swBot = 0;
  if (hasSleepWeight) {
    swTop = cursorY;
    swBot = cursorY + 54;
    cursorY = swBot + 16;
  }

  let railsStart = 0;
  const railPitch = 17;
  if (hasMeds) {
    railsStart = cursorY;
    cursorY = railsStart + medRails.length * railPitch + 10;
  }

  let labY = 0;
  if (hasLabsOrSyms) {
    labY = cursorY + 14;
    cursorY = labY + 16;
  }

  const bottomPlotY = cursorY - 6;
  const H = cursorY + 18;

  const seriesColors = [
    "var(--accent)",
    "var(--ok)",
    "var(--tb-series-4)",
    "var(--tb-series-2)",
    "var(--tb-series-5)",
    "var(--tb-series-3)",
  ];

  const scrollWrap = document.createElement("div");
  scrollWrap.className = "doctor-svg-scroll";
  scrollWrap.setAttribute("tabindex", "0");
  scrollWrap.setAttribute("role", "region");
  scrollWrap.setAttribute("aria-label", "Synchronized clinical flowsheet graph");

  const scrubBar = document.createElement("div");
  scrubBar.className = "doctor-scrub-bar num no-print";
  scrubBar.setAttribute("role", "status");
  scrubBar.setAttribute("aria-live", "polite");

  const labByDate = new Map();
  for (const lm of labMarkers) {
    if (lm?.date) labByDate.set(lm.date, lm);
  }
  const msByDate = new Map();
  for (const ms of milestones) {
    if (!ms?.date) continue;
    if (!msByDate.has(ms.date)) msByDate.set(ms.date, []);
    msByDate.get(ms.date).push(ms);
  }

  const draw = () => {
    scrollWrap.replaceChildren();
    const svg = svgEl("svg", {
      viewBox: `0 0 ${W} ${H}`,
      class: "pt-flowsheet-svg",
      role: "img",
      "aria-label": `Powsner-Tufte clinical flowsheet from ${dates[0]} to ${dates[dates.length - 1]}`,
    });

    // Lane 1: Blood Pressure
    if (hasBp) {
      const bpVals = [];
      for (const p of points) {
        if (p.bp_sys != null) bpVals.push(Number(p.bp_sys));
        if (p.bp_dia != null) bpVals.push(Number(p.bp_dia));
      }
      const targetSys = Number(flowsheet?.targets?.bp_sys || 120);
      const targetDia = Number(flowsheet?.targets?.bp_dia || 80);
      const bpMin = Math.min(65, Math.floor((Math.min(...bpVals, targetDia) - 6) / 5) * 5);
      const bpMax = Math.max(145, Math.ceil((Math.max(...bpVals, 130, targetSys) + 6) / 5) * 5);
      const yBp = (v) => bpBot - ((v - bpMin) / Math.max(10, bpMax - bpMin)) * (bpBot - bpTop);

      svg.append(svgEl("text", { x: 4, y: bpTop + 14, class: "pt-lane-lbl" }, "Blood Pressure"));
      svg.append(svgEl("text", { x: 4, y: bpTop + 26, class: "pt-axis-lbl" }, "mmHg · Sys / Dia"));

      // Soft 120/80 target band
      const bandTop = yBp(Math.min(bpMax, targetSys));
      const bandBot = yBp(Math.max(bpMin, targetDia - 5));
      if (bandBot > bandTop) {
        svg.append(
          svgEl("rect", {
            x: padL,
            y: bandTop.toFixed(1),
            width: plotW,
            height: (bandBot - bandTop).toFixed(1),
            fill: "var(--ok)",
            opacity: "0.08",
          }),
        );
      }

      for (const ref of [130, targetSys, targetDia]) {
        if (ref < bpMin || ref > bpMax) continue;
        const y = yBp(ref);
        const isTarget = ref === targetSys;
        svg.append(
          svgEl("line", {
            x1: padL,
            y1: y.toFixed(1),
            x2: W - padR,
            y2: y.toFixed(1),
            stroke: isTarget ? "var(--ok)" : "var(--border)",
            "stroke-dasharray": isTarget ? "4 3" : "2 3",
            "stroke-width": 1,
          }),
        );
        svg.append(
          svgEl(
            "text",
            { x: padL - 6, y: (y + 3).toFixed(1), "text-anchor": "end", class: "pt-axis-lbl" },
            String(ref),
          ),
        );
      }

      const sysPts = [];
      const diaPts = [];
      points.forEach((p, i) => {
        if (p.bp_sys != null && p.bp_dia != null) {
          sysPts.push({ x: xFor(i), y: yBp(Number(p.bp_sys)) });
          diaPts.push({ x: xFor(i), y: yBp(Number(p.bp_dia)) });
        }
      });
      if (sysPts.length >= 2) {
        svg.append(
          svgEl("path", {
            d: sysPts.map((pt, k) => `${k === 0 ? "M" : "L"}${pt.x.toFixed(1)},${pt.y.toFixed(1)}`).join(" "),
            fill: "none",
            stroke: "var(--danger)",
            "stroke-width": 1.9,
            "stroke-linecap": "round",
          }),
        );
      }
      if (diaPts.length >= 2) {
        svg.append(
          svgEl("path", {
            d: diaPts.map((pt, k) => `${k === 0 ? "M" : "L"}${pt.x.toFixed(1)},${pt.y.toFixed(1)}`).join(" "),
            fill: "none",
            stroke: "var(--accent)",
            "stroke-width": 1.65,
            "stroke-dasharray": "4 2",
            "stroke-linecap": "round",
          }),
        );
      }
      for (const pt of sysPts) {
        svg.append(
          svgEl("circle", { cx: pt.x.toFixed(1), cy: pt.y.toFixed(1), r: points.length > 60 ? 1.9 : 2.6, fill: "var(--danger)" }),
        );
      }
      for (const pt of diaPts) {
        svg.append(
          svgEl("circle", {
            cx: pt.x.toFixed(1),
            cy: pt.y.toFixed(1),
            r: points.length > 60 ? 1.8 : 2.3,
            fill: "var(--surface)",
            stroke: "var(--accent)",
            "stroke-width": 1.35,
          }),
        );
      }
    }

    // Lane 2: Sleep Duration and/or Weight 7d MA
    if (hasSleepWeight) {
      const targetSleep = Number(flowsheet?.targets?.sleep_hours || 7.5);
      svg.append(
        svgEl(
          "text",
          { x: 4, y: swTop + 14, class: "pt-lane-lbl" },
          hasSleep && hasWeight ? "Sleep & Weight" : hasSleep ? "Sleep Duration" : `Weight (${weightUnit})`,
        ),
      );
      svg.append(
        svgEl(
          "text",
          { x: 4, y: swTop + 26, class: "pt-axis-lbl" },
          hasSleep && hasWeight
            ? `hrs · 7d MA ${weightUnit}`
            : hasSleep
              ? `hrs · Goal ${targetSleep}h`
              : `7d moving avg`,
        ),
      );

      if (hasSleep) {
        const sVals = points.map((p) => p.sleep_hours).filter((v) => v != null).map(Number);
        const sMin = Math.min(5.5, Math.floor((Math.min(...sVals, targetSleep) - 0.5) * 2) / 2);
        const sMax = Math.max(8.5, Math.ceil((Math.max(...sVals, targetSleep) + 0.4) * 2) / 2);
        const ySl = (v) => swBot - ((v - sMin) / Math.max(0.5, sMax - sMin)) * (swBot - swTop);

        const ticks = [Math.round(sMax), targetSleep, Math.round(sMin)].filter((v, idx, arr) => arr.indexOf(v) === idx);
        for (const ref of ticks) {
          if (ref < sMin || ref > sMax) continue;
          const y = ySl(ref);
          const isGoal = ref === targetSleep;
          svg.append(
            svgEl("line", {
              x1: padL,
              y1: y.toFixed(1),
              x2: W - padR,
              y2: y.toFixed(1),
              stroke: isGoal ? "var(--ok)" : "var(--border)",
              "stroke-dasharray": isGoal ? "4 3" : "2 3",
              "stroke-width": 1,
            }),
          );
          svg.append(
            svgEl(
              "text",
              { x: padL - 6, y: (y + 3).toFixed(1), "text-anchor": "end", class: "pt-axis-lbl" },
              `${ref}h`,
            ),
          );
        }

        const slPts = [];
        points.forEach((p, i) => {
          if (p.sleep_hours != null) slPts.push({ x: xFor(i), y: ySl(Number(p.sleep_hours)) });
        });
        if (slPts.length >= 2) {
          svg.append(
            svgEl("path", {
              d: slPts.map((pt, k) => `${k === 0 ? "M" : "L"}${pt.x.toFixed(1)},${pt.y.toFixed(1)}`).join(" "),
              fill: "none",
              stroke: "var(--tb-series-4)",
              "stroke-width": 1.9,
              "stroke-linecap": "round",
            }),
          );
        }
        for (const pt of slPts) {
          svg.append(
            svgEl("circle", {
              cx: pt.x.toFixed(1),
              cy: pt.y.toFixed(1),
              r: points.length > 60 ? 1.7 : 2.3,
              fill: "var(--tb-series-4)",
            }),
          );
        }
      }

      if (hasWeight) {
        const wPtsRaw = [];
        points.forEach((p, i) => {
          const rawW = p.weight_ma7 ?? p.weight_lb;
          if (rawW != null) wPtsRaw.push({ i, v: lbToUnit(rawW) });
        });
        const wVals = wPtsRaw.map((w) => w.v);
        let wMin = Math.min(...wVals);
        let wMax = Math.max(...wVals);
        if (wMin === wMax) {
          wMin -= 1;
          wMax += 1;
        } else {
          const pad = (wMax - wMin) * 0.14;
          wMin -= pad;
          wMax += pad;
        }
        const yW = (v) => swBot - ((v - wMin) / Math.max(0.5, wMax - wMin)) * (swBot - swTop);

        if (!hasSleep) {
          for (const v of [wMax, (wMin + wMax) / 2, wMin]) {
            const y = yW(v);
            svg.append(
              svgEl("line", {
                x1: padL,
                y1: y.toFixed(1),
                x2: W - padR,
                y2: y.toFixed(1),
                stroke: "var(--border)",
                "stroke-dasharray": "2 3",
                "stroke-width": 1,
              }),
            );
            svg.append(
              svgEl(
                "text",
                { x: padL - 6, y: (y + 3).toFixed(1), "text-anchor": "end", class: "pt-axis-lbl" },
                v.toFixed(0),
              ),
            );
          }
        } else {
          // Right-axis min/max weight ticks when overlaid with Sleep
          svg.append(
            svgEl(
              "text",
              { x: W - padR + 5, y: (swTop + 6).toFixed(1), "text-anchor": "start", class: "pt-axis-lbl", fill: "var(--accent)" },
              Math.round(wMax).toString(),
            ),
          );
          svg.append(
            svgEl(
              "text",
              { x: W - padR + 5, y: (swBot + 2).toFixed(1), "text-anchor": "start", class: "pt-axis-lbl", fill: "var(--accent)" },
              Math.round(wMin).toString(),
            ),
          );
        }

        if (wPtsRaw.length >= 2) {
          svg.append(
            svgEl("path", {
              d: wPtsRaw
                .map((pt, k) => `${k === 0 ? "M" : "L"}${xFor(pt.i).toFixed(1)},${yW(pt.v).toFixed(1)}`)
                .join(" "),
              fill: "none",
              stroke: "var(--accent)",
              "stroke-width": hasSleep ? 1.55 : 2.0,
              "stroke-dasharray": hasSleep ? "5 3" : "",
              "stroke-linecap": "round",
            }),
          );
        }
      }
    }

    // Continuous vertical cross-lane Titration Step pins (spanning all vital & med lanes!)
    let lastLabelRight = -999;
    for (const ms of milestones) {
      const mIdx = dates.indexOf(ms.date);
      if (mIdx < 0) continue;
      const x = xFor(mIdx);
      svg.append(
        svgEl("line", {
          x1: x.toFixed(1),
          y1: Math.max(20, topPlotY - 6),
          x2: x.toFixed(1),
          y2: bottomPlotY,
          stroke: "var(--tb-series-4)",
          "stroke-dasharray": "3 3",
          "stroke-width": 1.35,
          opacity: "0.88",
        }),
      );
      const estW = Math.max(48, ms.short_label.length * 5.6);
      const anchorEnd = x + estW > W - padR;
      const drawX = anchorEnd ? x - 3 : x + 3;
      const leftEdge = anchorEnd ? drawX - estW : drawX;
      if (leftEdge >= lastLabelRight + 4) {
        svg.append(
          svgEl(
            "text",
            {
              x: drawX.toFixed(1),
              y: 16,
              "text-anchor": anchorEnd ? "end" : "start",
              class: "pt-ms-lbl",
            },
            ms.short_label,
          ),
        );
        lastLabelRight = leftEdge + estW;
      }
    }

    // Lane 3: Stacked MAR Medication Adherence Rails
    if (hasMeds) {
      const barW = Math.max(2.2, Math.min(14, colW - (points.length > 45 ? 1.2 : 3.2)));
      medRails.forEach((rail, rIdx) => {
        const y = railsStart + rIdx * railPitch;
        const fillCol = seriesColors[rIdx % seriesColors.length];
        const shortName = rail.name.length > 19 ? `${rail.name.slice(0, 18)}…` : rail.name;
        svg.append(svgEl("text", { x: 4, y: y + 9.5, class: "pt-lane-lbl" }, shortName));
        const bitmap = Array.isArray(rail.taken_bitmap) ? rail.taken_bitmap : [];
        for (let i = 0; i < points.length; i += 1) {
          const val = bitmap[i];
          if (val === -1 || val === undefined) continue;
          const rx = xFor(i) - barW / 2;
          if (val === 1) {
            svg.append(
              svgEl("rect", {
                x: rx.toFixed(1),
                y: y.toFixed(1),
                width: barW.toFixed(1),
                height: 10.5,
                rx: points.length > 60 ? 1 : 2,
                fill: fillCol,
                opacity: "0.9",
              }),
            );
          } else {
            svg.append(
              svgEl("rect", {
                x: rx.toFixed(1),
                y: y.toFixed(1),
                width: barW.toFixed(1),
                height: 10.5,
                rx: points.length > 60 ? 1 : 2,
                fill: "var(--tb-viz-track)",
                stroke: "var(--border)",
                "stroke-width": 0.7,
                opacity: "0.8",
              }),
            );
          }
        }
      });
    }

    // Lane 4: Lab Draw Diamonds & Symptom Ticks
    if (hasLabsOrSyms) {
      svg.append(svgEl("text", { x: 4, y: labY + 3, class: "pt-lane-lbl" }, "Labs & Syms"));
      svg.append(
        svgEl("line", {
          x1: padL,
          y1: labY,
          x2: W - padR,
          y2: labY,
          stroke: "var(--border)",
          "stroke-width": 1,
        }),
      );
      points.forEach((p, i) => {
        const x = xFor(i);
        if (p.symptom_count > 0) {
          svg.append(
            svgEl("rect", {
              x: (x - 2.4).toFixed(1),
              y: (labY - 4).toFixed(1),
              width: 4.8,
              height: 8,
              rx: 1,
              fill: "var(--danger)",
            }),
          );
        }
        const lm = labByDate.get(p.date);
        if (lm) {
          svg.append(
            svgEl("polygon", {
              points: `${x},${labY - 6} ${x + 5.5},${labY} ${x},${labY + 6} ${x - 5.5},${labY}`,
              fill: lm.flagged ? "var(--warm)" : "var(--accent)",
              stroke: "var(--surface)",
              "stroke-width": 1,
            }),
          );
          const nearRight = x > W - padR - 170;
          svg.append(
            svgEl(
              "text",
              {
                x: (nearRight ? x - 8 : x + 8).toFixed(1),
                y: (labY - 7).toFixed(1),
                "text-anchor": nearRight ? "end" : "start",
                class: "pt-lab-lbl",
              },
              lm.label,
            ),
          );
        }
      });
    }

    // X-axis date ticks (5 evenly spaced ticks)
    const tickCnt = Math.min(5, points.length);
    for (let k = 0; k < tickCnt; k += 1) {
      const idx = tickCnt === 1 ? 0 : Math.round((k * (points.length - 1)) / (tickCnt - 1));
      svg.append(
        svgEl(
          "text",
          { x: xFor(idx).toFixed(1), y: H - 4, "text-anchor": "middle", class: "pt-axis-lbl" },
          shortDate(dates[idx]),
        ),
      );
    }

    // Active scrub hairline (screen only via .no-print)
    const sx = xFor(activeIdx);
    svg.append(
      svgEl("line", {
        x1: sx.toFixed(1),
        y1: Math.max(14, topPlotY - 4),
        x2: sx.toFixed(1),
        y2: bottomPlotY,
        stroke: "var(--accent)",
        "stroke-width": 1.6,
        opacity: "0.85",
        class: "no-print",
      }),
    );

    // Interactive hit columns (desktop fine pointer) or single canvas scrub (coarse pointer)
    const isCoarse =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(pointer: coarse)").matches;
    if (isCoarse) {
      svg.setAttribute("tabindex", "0");
      svg.addEventListener("pointerdown", (ev) => {
        const rect = svg.getBoundingClientRect();
        if (!rect.width) return;
        const svgX = ((ev.clientX - rect.left) / rect.width) * W;
        const rawIdx = Math.floor((svgX - padL) / Math.max(1, colW));
        const clamped = Math.max(0, Math.min(points.length - 1, rawIdx));
        activeIdx = clamped;
        if (typeof onScrub === "function") onScrub(dates[activeIdx]);
        draw();
      });
    } else {
      points.forEach((p, i) => {
        const rx = padL + i * colW;
        const ariaBits = [prettyDate(p.date)];
        if (p.bp_sys != null && p.bp_dia != null) ariaBits.push(`BP ${Math.round(p.bp_sys)}/${Math.round(p.bp_dia)}`);
        if (p.sleep_hours != null) ariaBits.push(`Sleep ${p.sleep_hours}h`);
        if (p.weight_lb != null) ariaBits.push(`Weight ${lbToUnit(p.weight_lb)} ${weightUnit}`);
        const hit = svgEl("rect", {
          class: "pt-hit no-print",
          x: rx.toFixed(1),
          y: Math.max(20, topPlotY - 6),
          width: Math.max(4, colW).toFixed(1),
          height: Math.max(20, bottomPlotY - Math.max(20, topPlotY - 6)),
          tabindex: i === activeIdx ? "0" : "-1",
          role: "button",
          "aria-label": ariaBits.join(", "),
        });
        const pick = () => {
          activeIdx = i;
          if (typeof onScrub === "function") onScrub(p.date);
          draw();
        };
        hit.addEventListener("pointerenter", (ev) => {
          if (ev.pointerType === "mouse") pick();
        });
        hit.addEventListener("click", pick);
        hit.addEventListener("keydown", (ev) => {
          if (ev.key === "ArrowRight" && activeIdx < points.length - 1) {
            ev.preventDefault();
            activeIdx += 1;
            if (typeof onScrub === "function") onScrub(dates[activeIdx]);
            draw();
            focusInteractiveEl(scrollWrap.querySelectorAll(".pt-hit")[activeIdx]);
          } else if (ev.key === "ArrowLeft" && activeIdx > 0) {
            ev.preventDefault();
            activeIdx -= 1;
            if (typeof onScrub === "function") onScrub(dates[activeIdx]);
            draw();
            focusInteractiveEl(scrollWrap.querySelectorAll(".pt-hit")[activeIdx]);
          }
        });
        svg.append(hit);
      });
    }

    scrollWrap.append(svg);

    // Inline scrub readout strip
    const cur = points[activeIdx] || points[points.length - 1];
    scrubBar.replaceChildren();
    const leftSpan = document.createElement("span");
    const dateStrong = document.createElement("strong");
    dateStrong.textContent = `${prettyDate(cur.date)}: `;
    const metricBits = [];
    if (cur.bp_sys != null && cur.bp_dia != null) {
      metricBits.push(`BP ${Math.round(cur.bp_sys)}/${Math.round(cur.bp_dia)} mmHg`);
    }
    if (cur.sleep_hours != null) metricBits.push(`Sleep ${cur.sleep_hours}h`);
    if (cur.weight_lb != null) metricBits.push(`Weight ${lbToUnit(cur.weight_lb)} ${weightUnit}`);
    leftSpan.append(dateStrong, document.createTextNode(metricBits.length ? metricBits.join(" · ") : "No vitals logged"));

    const rightBits = [];
    for (const r of medRails.slice(0, 3)) {
      const bit = r.taken_bitmap?.[activeIdx];
      if (bit === 1) rightBits.push(`${r.name}: taken`);
      else if (bit === 0) rightBits.push(`${r.name}: missed`);
    }
    if (cur.symptoms?.length) rightBits.push(`Symptom: ${cur.symptoms.join(", ")}`);
    const dayLab = labByDate.get(cur.date);
    if (dayLab) rightBits.push(dayLab.label);
    const dayMs = msByDate.get(cur.date);
    if (dayMs?.length) rightBits.push(dayMs.map((m) => m.short_label).join(", "));

    const rightSpan = document.createElement("span");
    rightSpan.className = "muted";
    rightSpan.textContent = rightBits.join(" · ");
    scrubBar.append(leftSpan, rightSpan);
  };

  container.append(scrollWrap, scrubBar);
  draw();
}

/**
 * Time-of-Day scatter + period-average curve for multi-daily custom trackers (e.g. Energy through the day).
 * @param {HTMLElement} container
 * @param {Array<{ local_date: string, occurred_at: string, time_min: number | null, value: number, note?: string }>} readings
 * @param {Record<string, any>} [opts]
 */
export function renderTimeOfDayChart(container, readings, opts = {}) {
  if (!container) return;
  const pts = (readings || []).filter(
    (r) => r && r.time_min !== null && r.time_min !== undefined && !Number.isNaN(Number(r.value)),
  );
  if (!pts.length) {
    renderEmpty(container, opts.emptyText || "Log timestamped readings throughout the day to see your daily curve.");
    return;
  }

  const width = 560;
  const height = 215;
  const padL = 44;
  const padR = 16;
  const padT = 18;
  const padB = 34;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const yVals = pts.map((p) => Number(p.value));
  const yMin = opts.yMin !== undefined && opts.yMin !== null ? Number(opts.yMin) : Math.min(...yVals);
  const rawMax = opts.yMax !== undefined && opts.yMax !== null ? Number(opts.yMax) : Math.max(...yVals);
  const yMax = rawMax <= yMin ? yMin + 1 : rawMax;
  const unit = opts.unit || "";

  // Display 5:00 AM (300m) through 11:00 PM (1380m), expanding if readings fall outside
  const minT = Math.min(360, ...pts.map((p) => Number(p.time_min)));
  const maxT = Math.max(1380, ...pts.map((p) => Number(p.time_min)));
  const xForMin = (m) => padL + ((m - minT) / Math.max(60, maxT - minT)) * plotW;
  const yForVal = (v) => padT + plotH - ((v - yMin) / (yMax - yMin)) * plotH;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "chart-svg",
    role: "img",
    "aria-label": opts.ariaLabel || "Time of day trend",
  });

  // 4 subtle period bands (Morning 5-11, Midday 11-15, Afternoon 15-19, Evening 19-24)
  const periods = [
    { label: "Morning", start: 300, end: 660, mid: 480 },
    { label: "Midday", start: 660, end: 900, mid: 780 },
    { label: "Afternoon", start: 900, end: 1140, mid: 1020 },
    { label: "Evening", start: 1140, end: 1440, mid: 1260 },
  ];

  // Horizontal grid + Y ticks
  const ySteps = yMax - yMin <= 5 && Number.isInteger(yMin) && Number.isInteger(yMax)
    ? Array.from({ length: yMax - yMin + 1 }, (_, i) => yMin + i)
    : [yMin, yMin + (yMax - yMin) * 0.5, yMax];
  for (const v of ySteps) {
    const y = yForVal(v);
    svg.append(
      svgEl("line", {
        x1: padL,
        x2: width - padR,
        y1: y.toFixed(1),
        y2: y.toFixed(1),
        stroke: "var(--border)",
        "stroke-width": 1,
        opacity: "0.75",
      }),
    );
    svg.append(
      svgEl(
        "text",
        {
          x: padL - 7,
          y: (y + 3.5).toFixed(1),
          "text-anchor": "end",
          class: "chart-axis-text",
        },
        Number.isInteger(v) ? String(v) : v.toFixed(1),
      ),
    );
  }

  // Period dividers + average curve
  const avgCurvePts = [];
  for (const per of periods) {
    const xStart = Math.max(padL, xForMin(per.start));
    const xEnd = Math.min(width - padR, xForMin(per.end));
    if (xStart > padL && xStart < width - padR) {
      svg.append(
        svgEl("line", {
          x1: xStart.toFixed(1),
          x2: xStart.toFixed(1),
          y1: padT,
          y2: padT + plotH,
          stroke: "var(--border)",
          "stroke-dasharray": "3 3",
          opacity: "0.65",
        }),
      );
    }
    const labelX = (xStart + xEnd) / 2;
    svg.append(
      svgEl(
        "text",
        {
          x: labelX.toFixed(1),
          y: height - 10,
          "text-anchor": "middle",
          class: "chart-axis-text",
        },
        per.label,
      ),
    );
    const inPeriod = pts.filter((p) => {
      const tm = Number(p.time_min);
      return per.label === "Morning" ? tm < per.end : tm >= per.start && tm < per.end;
    });
    if (inPeriod.length) {
      const avgV = inPeriod.reduce((acc, item) => acc + Number(item.value), 0) / inPeriod.length;
      avgCurvePts.push({
        label: per.label,
        x: xForMin(Math.max(minT + 15, Math.min(maxT - 15, per.mid))),
        y: yForVal(avgV),
        avg: avgV,
        n: inPeriod.length,
      });
    }
  }

  // Scatter points for individual readings
  for (const p of pts) {
    const cx = xForMin(Number(p.time_min));
    const cy = yForVal(Number(p.value));
    svg.append(
      svgEl("circle", {
        cx: cx.toFixed(1),
        cy: cy.toFixed(1),
        r: 3.4,
        fill: opts.color || "var(--accent)",
        opacity: "0.35",
      }),
    );
  }

  // Connect period averages
  if (avgCurvePts.length >= 2) {
    const d = avgCurvePts.map((pt, i) => `${i === 0 ? "M" : "L"}${pt.x.toFixed(1)},${pt.y.toFixed(1)}`).join(" ");
    svg.append(
      svgEl("path", {
        d,
        fill: "none",
        stroke: opts.color || "var(--accent)",
        "stroke-width": 2.4,
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
      }),
    );
  }

  for (const pt of avgCurvePts) {
    svg.append(
      svgEl("circle", {
        cx: pt.x.toFixed(1),
        cy: pt.y.toFixed(1),
        r: 4.8,
        fill: opts.color || "var(--accent)",
        stroke: "var(--surface)",
        "stroke-width": 1.6,
      }),
    );
    svg.append(
      svgEl(
        "text",
        {
          x: pt.x.toFixed(1),
          y: Math.max(padT + 10, pt.y - 9).toFixed(1),
          "text-anchor": "middle",
          class: "chart-axis-text",
          "font-weight": "600",
        },
        `${formatChartVal(pt.avg, unit)} (n=${pt.n})`,
      ),
    );
  }

  container.replaceChildren(svg);
}
