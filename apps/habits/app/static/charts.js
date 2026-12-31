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

/**
 * Renders a 780px SVG chart for all enabled 1–3 tap-bar metrics.
 */
export function renderScaleTrendChart(
  container,
  scaleSeriesList,
  windowDays = 30,
  { onSelectDate = null, overlayExperiment = null, overlapDates = [] } = {},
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

  const expDoneSet = new Set(overlayExperiment?.done_dates || []);
  const expPartialSet = new Set(overlayExperiment?.partial_dates || []);
  const overlapSet = new Set(Array.isArray(overlapDates) ? overlapDates : []);
  const hasOverlay = Boolean(overlayExperiment && expDoneSet.size > 0);
  const hasOverlap = overlapSet.size > 0;

  const stage = document.createElement("div");
  stage.className = "chart-stage";

  const width = 780;
  const height = hasOverlay ? 210 : 194;
  const padL = 52;
  const padR = 24;
  const padT = 22;
  const padB = hasOverlay ? 40 : 32;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  const svg = el("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "trend-svg",
    role: "img",
    "aria-label": `${dates.length}-day ${list.map((m) => m.label).join(", ")} chart`,
  });

  const yFor = (val) => padT + innerH - ((val - 1) / 2) * innerH;
  const xFor = (idx) =>
    dates.length <= 1 ? padL + innerW / 2 : padL + (idx / (dates.length - 1)) * innerW;
  const colW = dates.length <= 1 ? innerW : innerW / (dates.length - 1);

  if (hasOverlay) {
    const bandW = Math.max(8, Math.min(28, colW * 0.72));
    dates.forEach((d, idx) => {
      if (!expDoneSet.has(d)) return;
      const x = xFor(idx);
      const isPartial = expPartialSet.has(d);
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
  const step = Math.max(1, Math.ceil(dates.length / 6));
  dates.forEach((d, idx) => {
    const isEdge = idx === 0 || idx === dates.length - 1;
    const isTick = idx % step === 0 && dates.length - 1 - idx >= Math.ceil(step / 2);
    if (isEdge || isTick) {
      svg.append(
        el(
          "text",
          { x: xFor(idx), y: height - 8, "text-anchor": "middle", class: "chart-axis-label" },
          shortDate(d),
        ),
      );
    }
  });

  // Draw series lines & dots
  list.forEach((ms, sIdx) => {
    const pal = SCALE_PALETTE[sIdx % SCALE_PALETTE.length];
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
    (ms.points || []).forEach((pt, idx) => {
      if (pt.value == null) return;
      svg.append(
        el("circle", {
          cx: xFor(idx).toFixed(1),
          cy: yFor(pt.value).toFixed(1),
          r: sIdx === 0 ? 4 : 3.4,
          class: `chart-dot ${pal.dot}`,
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

    if (hasOverlay && expDoneSet.has(d)) {
      const ov = document.createElement("div");
      ov.className = "chart-tooltip-exp";
      ov.textContent = `${overlayExperiment.title}: ${expPartialSet.has(d) ? "Partial" : "Done"}`;
      tooltip.append(ov);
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
      lbl.textContent = "Open day";
      openBtn.append(lbl, makeUiIcon("arrow-right"));
      openBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        onSelectDate(d);
      });
      foot.append(openBtn);
      tooltip.append(foot);
    }

    clampTooltipPixels(stage, tooltip, x, width);
  };

  const hitW = Math.max(12, Math.min(34, colW));
  const hitLayer = el("g", { class: "chart-hit-layer" });
  dates.forEach((d, idx) => {
    const anyVal = list.some((ms) => ms.points?.[idx]?.value != null);
    if (!anyVal && !(hasOverlay && expDoneSet.has(d))) return;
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
      if (typeof onSelectDate === "function") onSelectDate(d);
    });
    hit.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        if (typeof onSelectDate === "function") onSelectDate(d);
      } else if (ev.key === "Escape") {
        hideTooltip();
      }
    });
    hitLayer.append(hit);
  });

  svg.append(hitLayer);
  svg.addEventListener("click", () => {
    if (pinnedIdx !== -1) hideTooltip();
  });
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
 * with daily values, dashed 7-day moving average, and lag-shifted experiment overlay shading.
 */
export function renderContinuousChart(
  container,
  metricSeries,
  { onSelectDate = null, overlayExperiment = null, overlapDates = [] } = {},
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
  const lagDays = Number(metricSeries.lag_days || 0);

  // Shift experiment done dates forward by lagDays so e.g. Tuesday's habit highlights Wednesday's sleep!
  const expDoneSet = new Set(
    (overlayExperiment?.done_dates || []).map((d) => shiftIso(d, lagDays)),
  );
  const expPartialSet = new Set(
    (overlayExperiment?.partial_dates || []).map((d) => shiftIso(d, lagDays)),
  );
  const overlapSet = new Set(
    (Array.isArray(overlapDates) ? overlapDates : []).map((d) => shiftIso(d, lagDays)),
  );
  const hasOverlay = Boolean(overlayExperiment && expDoneSet.size > 0);
  const hasOverlap = overlapSet.size > 0;

  const rawMin = Math.min(...validVals);
  const rawMax = Math.max(...validVals);
  const span = Math.max(rawMax - rawMin, unit === "hrs" ? 1.5 : 2.0);
  const yMin = Math.max(0, Math.floor((rawMin - span * 0.15) * 2) / 2);
  const yMax = Math.ceil((rawMax + span * 0.15) * 2) / 2;
  const yMid = (yMin + yMax) / 2;

  const stage = document.createElement("div");
  stage.className = "chart-stage";

  const width = 780;
  const height = hasOverlay ? 210 : 194;
  const padL = 56;
  const padR = 24;
  const padT = 20;
  const padB = hasOverlay ? 40 : 32;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  const svg = el("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "trend-svg",
    role: "img",
    "aria-label": `${points.length}-day ${metricSeries.label} (${unit}) chart`,
  });

  const yFor = (val) => padT + innerH - ((val - yMin) / Math.max(0.01, yMax - yMin)) * innerH;
  const xFor = (idx) =>
    points.length <= 1 ? padL + innerW / 2 : padL + (idx / (points.length - 1)) * innerW;
  const colW = points.length <= 1 ? innerW : innerW / (points.length - 1);

  if (hasOverlay) {
    const bandW = Math.max(8, Math.min(28, colW * 0.72));
    points.forEach((pt, idx) => {
      if (!expDoneSet.has(pt.date)) return;
      const x = xFor(idx);
      const isPartial = expPartialSet.has(pt.date);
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

  const step = Math.max(1, Math.ceil(points.length / 6));
  points.forEach((pt, idx) => {
    const isEdge = idx === 0 || idx === points.length - 1;
    const isTick = idx % step === 0 && points.length - 1 - idx >= Math.ceil(step / 2);
    if (isEdge || isTick) {
      svg.append(
        el("text", { x: xFor(idx), y: height - 8, "text-anchor": "middle", class: "chart-axis-label" }, shortDate(pt.date)),
      );
    }
  });

  // Daily line & 7d MA line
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

  points.forEach((pt, idx) => {
    if (pt.value == null) return;
    svg.append(
      el("circle", {
        cx: xFor(idx).toFixed(1),
        cy: yFor(pt.value).toFixed(1),
        r: 3.8,
        class: "chart-dot dot-continuous",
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
    if (pt.ma7 != null) bits.push(`7d avg ${fmtVal(pt.ma7, unit)}`);
    metricsEl.textContent = bits.join(" · ") || "No reading";
    tooltip.append(metricsEl);

    if (hasOverlay && expDoneSet.has(pt.date)) {
      const ov = document.createElement("div");
      ov.className = "chart-tooltip-exp";
      const lagNote = lagDays ? " (prior day)" : "";
      ov.textContent = `${overlayExperiment.title}${lagNote}: ${expPartialSet.has(pt.date) ? "Partial" : "Done"}`;
      tooltip.append(ov);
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
      lbl.textContent = "Open day";
      openBtn.append(lbl, makeUiIcon("arrow-right"));
      openBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        onSelectDate(pt.date);
      });
      foot.append(openBtn);
      tooltip.append(foot);
    }

    clampTooltipPixels(stage, tooltip, x, width);
  };

  const hitW = Math.max(12, Math.min(34, colW));
  const hitLayer = el("g", { class: "chart-hit-layer" });
  points.forEach((pt, idx) => {
    if (pt.value == null && !(hasOverlay && expDoneSet.has(pt.date))) return;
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
      if (typeof onSelectDate === "function") onSelectDate(pt.date);
    });
    hit.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        if (typeof onSelectDate === "function") onSelectDate(pt.date);
      } else if (ev.key === "Escape") {
        hideTooltip();
      }
    });
    hitLayer.append(hit);
  });

  svg.append(hitLayer);
  svg.addEventListener("click", () => {
    if (pinnedIdx !== -1) hideTooltip();
  });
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
  const items = [
    ["swatch-continuous", `${metricSeries.label}${unit ? ` (${unit})` : ""}`],
    ["swatch-ma7", "7-day avg"],
  ];
  if (hasOverlay) {
    items.push([
      "swatch-exp",
      `Trial: ${overlayExperiment.title.slice(0, 22)}${lagDays ? " (+1d)" : ""}`,
    ]);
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
export function renderScatterChart(container, exp, outcomeSpec) {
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

  const width = 780;
  const height = 224;
  const padL = 56;
  const padR = 26;
  const padT = 22;
  const padB = 38;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  const svg = el("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "trend-svg",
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

  // X ticks (4 evenly spaced)
  for (let i = 0; i <= 3; i += 1) {
    const xv = xMin + (i / 3) * (xMax - xMin);
    const x = xFor(xv);
    const lbl = isTimeX
      ? fmtMinutes12h(xv)
      : `${Math.abs(xv - Math.round(xv)) < 0.1 ? Math.round(xv) : xv.toFixed(1)}${xUnit && xUnit !== "time" ? ` ${xUnit}` : ""}`;
    svg.append(el("text", { x, y: height - 10, "text-anchor": "middle", class: "chart-axis-label" }, lbl));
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

  const showTip = (pt, sx) => {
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

    if (overlapSet.has(pt.date)) {
      const cf = document.createElement("div");
      cf.className = "chart-tooltip-warn";
      cf.textContent = "Same-outcome overlap day";
      tooltip.append(cf);
    }
    clampTooltipPixels(stage, tooltip, sx, width);
  };

  points.forEach((pt) => {
    const cx = xFor(Number(pt.x));
    const cy = yFor(Number(pt.y));
    const isOv = overlapSet.has(pt.date);
    const dot = el("circle", {
      cx: cx.toFixed(1),
      cy: cy.toFixed(1),
      r: 5.5,
      class: isOv ? "scatter-dot is-overlap" : "scatter-dot",
      tabindex: "0",
      role: "button",
      "aria-label": `${prettyDate(pt.date)}: ${pt.x_display}, ${fmtVal(pt.y, yUnit, isScaleY)}`,
    });
    dot.addEventListener("pointerenter", () => showTip(pt, cx));
    dot.addEventListener("focus", () => showTip(pt, cx));
    dot.addEventListener("click", (ev) => {
      ev.stopPropagation();
      showTip(pt, cx);
    });
    svg.append(dot);
  });

  stage.addEventListener("pointerleave", () => {
    tooltip.hidden = true;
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
export function renderSessionCompareChart(container, exp, outcomeSpec, { mode = "compare" } = {}) {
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
  const width = 780;
  const height = 220;
  const padL = 58;
  const padR = 26;
  const padT = 22;
  const padB = 38;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;
  const yFor = (v) => padT + innerH - ((v - yMin) / Math.max(0.01, yMax - yMin)) * innerH;

  const svg = el("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "trend-svg",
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
      nEl.className = "tiny muted";
      nEl.textContent = s.note;
      tooltip.append(nEl);
    }
    clampTooltipPixels(stage, tooltip, sx, width);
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
      const cx = xForIdx(idx);
      const cy = yFor(s.outcome_num);
      const dot = el("circle", {
        cx: cx.toFixed(1),
        cy: cy.toFixed(1),
        r: 5.5,
        class: s.exposure === "without" ? "session-dot-without" : "session-dot-with",
        tabindex: "0",
        role: "button",
        "aria-label": `${prettyDate(s.date)} ${s.exposure}: ${s.outcome_num}`,
      });
      dot.addEventListener("pointerenter", () => showSessionTip(s, cx));
      dot.addEventListener("focus", () => showSessionTip(s, cx));
      dot.addEventListener("click", (ev) => {
        ev.stopPropagation();
        showSessionTip(s, cx);
      });
      svg.append(dot);
    });

    const step = Math.max(1, Math.ceil(sessions.length / 6));
    sessions.forEach((s, idx) => {
      if (idx === 0 || idx === sessions.length - 1 || idx % step === 0) {
        svg.append(
          el("text", { x: xForIdx(idx), y: height - 10, "text-anchor": "middle", class: "chart-axis-label" }, shortDate(s.date)),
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
    const barW = 104;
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
        const cx = grp.cx + dx;
        const cy = yFor(s.outcome_num);
        const dot = el("circle", {
          cx: cx.toFixed(1),
          cy: cy.toFixed(1),
          r: 5.2,
          class: grp.dotCls,
          tabindex: "0",
          role: "button",
          "aria-label": `${prettyDate(s.date)} ${grp.key}: ${s.outcome_num}`,
        });
        dot.addEventListener("pointerenter", () => showSessionTip(s, cx));
        dot.addEventListener("focus", () => showSessionTip(s, cx));
        dot.addEventListener("click", (ev) => {
          ev.stopPropagation();
          showSessionTip(s, cx);
        });
        svg.append(dot);
      });

      svg.append(
        el("text", { x: grp.cx, y: height - 10, "text-anchor": "middle", class: "chart-axis-label" }, grp.label),
      );
    }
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
