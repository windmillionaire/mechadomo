/* Lightweight, zero-dependency interactive SVG charts for Focus Lab. */
import { makeUiIcon } from "toolbox-ui";

const SVG_NS = "http://www.w3.org/2000/svg";

function el(tag, attrs = {}, text = "") {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    node.setAttribute(k, String(v));
  }
  if (text) node.textContent = text;
  return node;
}

function shortDate(iso) {
  if (!iso || iso.length < 10) return "";
  const [, m, d] = iso.split("-");
  return `${Number(m)}/${Number(d)}`;
}

function prettyDate(iso) {
  if (!iso || iso.length < 10) return iso || "";
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

function fmtMetric(val) {
  const n = Number(val);
  return Number.isFinite(n) ? n.toFixed(2) : "—";
}

function diamondPoints(cx, cy, r) {
  return `${cx.toFixed(1)},${(cy - r).toFixed(1)} ${(cx + r).toFixed(1)},${cy.toFixed(1)} ${cx.toFixed(1)},${(cy + r).toFixed(1)} ${(cx - r).toFixed(1)},${cy.toFixed(1)}`;
}

function clampTooltipPixels(stage, tooltip, anchorX, svgWidth) {
  tooltip.hidden = false;
  const stageW = stage.clientWidth || svgWidth;
  const tipW = tooltip.offsetWidth || 180;
  const pxAnchor = (anchorX / svgWidth) * stageW;
  const maxLeft = Math.max(4, stageW - tipW - 4);
  const clampedLeft = Math.max(4, Math.min(maxLeft, pxAnchor - tipW / 2));
  tooltip.style.left = `${Math.round(clampedLeft)}px`;
}

/**
 * Renders a calm, interactive Focus, Mood, and optional Energy trend SVG synced to
 * the selected timeframe window, with optional experiment check-in overlay, crash/wear-off
 * markers, hover/tap/keyboard-focus tooltips, and click-a-day navigation.
 */
export function renderTrendChart(
  container,
  fullSeries,
  windowDays = 30,
  {
    showEnergy = false,
    onSelectDate = null,
    overlayExperiment = null,
    facetLabels = null,
    milestones = [],
    activeMilestoneId = "",
    compareSpan = 14,
    onSelectMilestone = null,
  } = {},
) {
  container.replaceChildren();
  const fLbl = facetLabels?.focus?.label || "Focus";
  const mLbl = facetLabels?.mood?.label || "Mood";
  const eLbl = facetLabels?.energy?.label || "Energy";
  const fOn = facetLabels?.focus?.enabled !== false;
  const mOn = facetLabels?.mood?.enabled !== false;
  const eOn = facetLabels?.energy?.enabled !== false;
  const all = fullSeries || [];
  const days = Math.max(7, Number(windowDays) || all.length || 14);
  const series = all.slice(-days);
  const hasAny = series.some(
    (d) => (fOn && d.focus != null) || (mOn && d.mood != null) || (showEnergy && eOn && d.energy != null),
  );
  if (!hasAny) {
    const empty = document.createElement("p");
    empty.className = "muted small-note";
    empty.textContent = `Log at least 2 days to plot the ${days}-day chart.`;
    container.append(empty);
    return;
  }

  const expDoneSet = new Set(overlayExperiment?.done_dates || []);
  const expPartialSet = new Set(overlayExperiment?.partial_dates || []);
  const hasOverlay = Boolean(overlayExperiment && expDoneSet.size > 0);
  const hasAnyDrops = series.some((pt) => Boolean(pt.has_crash || pt.has_wear_off));

  const dateToIdx = new Map();
  series.forEach((pt, idx) => dateToIdx.set(pt.date, idx));
  const placedMilestones = (Array.isArray(milestones) ? milestones : [])
    .map((ms) => {
      const idx = dateToIdx.get(String(ms.effective_date || "").slice(0, 10));
      return idx !== undefined ? { ...ms, idx } : null;
    })
    .filter(Boolean);
  const hasMilestones = placedMilestones.length > 0;
  const activeMs =
    placedMilestones.find((m) => m.id === activeMilestoneId) ||
    placedMilestones[placedMilestones.length - 1] ||
    null;

  const stage = document.createElement("div");
  stage.className = "chart-stage";

  const width = 560;
  const height = hasMilestones ? (hasOverlay ? 232 : 220) : hasOverlay ? 214 : 200;
  const padL = 52;
  const padR = 26;
  const padT = hasMilestones ? (hasAnyDrops ? 44 : 38) : hasAnyDrops ? 28 : 24;
  const padB = hasOverlay ? 40 : 32;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  const svg = el("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "trend-svg",
    role: "img",
    "aria-label": `${series.length}-day ${fLbl}, ${mLbl}${showEnergy && eOn ? `, and ${eLbl}` : ""}${hasOverlay ? `, with ${overlayExperiment.title} overlay` : ""}${hasMilestones ? `, with ${placedMilestones.length} medication regimen markers` : ""} chart`,
  });

  const yFor = (val) => padT + innerH - ((val - 1) / 2) * innerH;
  const xFor = (idx) =>
    series.length <= 1 ? padL + innerW / 2 : padL + (idx / (series.length - 1)) * innerW;

  const colW = series.length <= 1 ? innerW : innerW / (series.length - 1);

  // Subtle Before/After titration comparison bands behind gridlines when a milestone is active
  if (activeMs) {
    const span = Math.max(1, Number(compareSpan) || 14);
    const bStart = Math.max(0, activeMs.idx - span);
    const aEnd = Math.min(series.length - 1, activeMs.idx + span);
    const xB1 = xFor(bStart);
    const xMid = xFor(activeMs.idx);
    const xA2 = xFor(aEnd);
    if (xMid > xB1) {
      svg.append(
        el("rect", {
          x: xB1.toFixed(1),
          y: padT,
          width: (xMid - xB1).toFixed(1),
          height: innerH,
          class: "milestone-band-before",
        }),
      );
    }
    if (xA2 > xMid) {
      svg.append(
        el("rect", {
          x: xMid.toFixed(1),
          y: padT,
          width: (xA2 - xMid).toFixed(1),
          height: innerH,
          class: "milestone-band-after",
        }),
      );
    }
  }

  // Subtle vertical experiment-day bands behind the lines + bottom-rail ticks
  if (hasOverlay) {
    const bandW = Math.max(4, Math.min(18, colW * 0.72));
    const tickY = height - padB + 6;
    series.forEach((pt, idx) => {
      if (!expDoneSet.has(pt.date)) return;
      const isPartial = expPartialSet.has(pt.date);
      const x = xFor(idx);
      svg.append(
        el("rect", {
          x: (x - bandW / 2).toFixed(1),
          y: padT,
          width: bandW.toFixed(1),
          height: innerH,
          rx: 2,
          class: isPartial ? "chart-exp-band chart-exp-band-partial" : "chart-exp-band",
        }),
      );
      svg.append(
        el("rect", {
          x: (x - Math.max(3, bandW / 2)).toFixed(1),
          y: tickY,
          width: Math.max(6, bandW).toFixed(1),
          height: 5,
          rx: 2.5,
          class: isPartial ? "chart-exp-tick chart-exp-tick-partial" : "chart-exp-tick",
        }),
      );
    });
  }

  // Horizontal guide lines for 1, 2, 3
  const levelLabels = { 3: "High", 2: "Mid", 1: "Low" };
  for (const level of [1, 2, 3]) {
    const y = yFor(level);
    svg.append(
      el("line", {
        x1: padL,
        y1: y,
        x2: width - padR,
        y2: y,
        class: "chart-grid",
      }),
    );
    svg.append(
      el(
        "text",
        {
          x: padL - 10,
          y: y + 4,
          "text-anchor": "end",
          class: "chart-axis-label",
        },
        levelLabels[level],
      ),
    );
  }

  // Active day crosshair guide (hidden until hovered/tapped/focused)
  const guideLine = el("line", {
    x1: padL,
    y1: padT - 8,
    x2: padL,
    y2: height - padB,
    class: "chart-active-guide",
    visibility: "hidden",
  });
  svg.append(guideLine);

  // Adaptive x-axis label stride so 14/30/60/90-day labels stay clean & non-overlapping
  const labelStep = Math.max(1, Math.ceil(series.length / 7));
  const lastIdx = series.length - 1;
  const dotR = series.length > 50 ? 2.5 : series.length > 24 ? 3.2 : 4;
  const medR = series.length > 50 ? 2.5 : 3.5;
  const dropR = series.length > 50 ? 3.0 : 3.8;

  // Med-day top dots, crash/wear-off diamonds, and x-axis labels
  const medDotY = hasMilestones ? 24 : 9;
  const dropDiamondY = hasMilestones ? 34 : 19;
  series.forEach((pt, idx) => {
    const x = xFor(idx);
    if (pt.med_status === "taken" || pt.med_status === "half") {
      svg.append(
        el("circle", {
          cx: x,
          cy: medDotY,
          r: pt.med_status === "half" ? Math.max(2, medR - 0.8) : medR,
          class: "chart-med-dot",
        }),
      );
    }
    if (pt.has_crash) {
      svg.append(
        el("polygon", {
          points: diamondPoints(x, dropDiamondY, dropR),
          class: "chart-crash-marker",
        }),
      );
    } else if (pt.has_wear_off) {
      svg.append(
        el("polygon", {
          points: diamondPoints(x, dropDiamondY, Math.max(2.6, dropR - 0.5)),
          class: "chart-wearoff-marker",
        }),
      );
    }
    const isEdge = idx === 0 || idx === lastIdx;
    const isTick = idx % labelStep === 0 && lastIdx - idx >= Math.ceil(labelStep / 2);
    if (isEdge || isTick) {
      svg.append(
        el(
          "text",
          {
            x,
            y: height - 8,
            "text-anchor": "middle",
            class: "chart-axis-label",
          },
          shortDate(pt.date),
        ),
      );
    }
  });

  // Vertical dashed titration milestone lines (rendered behind rating paths)
  if (hasMilestones) {
    for (const ms of placedMilestones) {
      const mx = xFor(ms.idx);
      const isSel = activeMs && ms.id === activeMs.id;
      svg.append(
        el("line", {
          x1: mx.toFixed(1),
          y1: 19,
          x2: mx.toFixed(1),
          y2: height - padB,
          class: isSel ? "milestone-line" : "milestone-line is-secondary",
        }),
      );
    }
  }

  const drawLine = (key, lineClass, dotClass) => {
    let pathD = "";
    let penDown = false;
    series.forEach((pt, idx) => {
      const val = pt[key];
      if (val == null) {
        penDown = false;
        return;
      }
      const x = xFor(idx);
      const y = yFor(val);
      pathD += `${penDown ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)} `;
      penDown = true;
    });
    if (pathD) {
      svg.append(el("path", { d: pathD.trim(), class: `chart-line ${lineClass}` }));
    }
    series.forEach((pt, idx) => {
      const val = pt[key];
      if (val == null) return;
      svg.append(
        el("circle", {
          cx: xFor(idx),
          cy: yFor(val),
          r: dotR,
          class: `chart-dot ${dotClass}`,
        }),
      );
    });
  };

  if (showEnergy && eOn) {
    drawLine("energy", "line-energy", "dot-energy");
  }
  if (fOn) drawLine("focus", "line-focus", "dot-focus");
  if (mOn) drawLine("mood", "line-mood", "dot-mood");

  // Interactive HTML tooltip popover (works on hover, touch tap, and keyboard focus)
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
    const pt = series[idx];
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
    const dateEl = document.createElement("strong");
    dateEl.textContent = prettyDate(pt.date);
    head.append(dateEl);
    if (pt.med_status === "taken" || pt.med_status === "half") {
      const mb = document.createElement("span");
      mb.className = "badge badge-accent";
      const names = Array.isArray(pt.med_names_taken) ? pt.med_names_taken.filter(Boolean) : [];
      if (names.length) {
        const joined = names.join(" + ");
        mb.textContent = joined.length > 28 ? `${names.length} Meds` : joined;
        mb.title = joined;
      } else {
        mb.textContent = pt.med_status === "half" ? "Half Med" : "Med Day";
      }
      head.append(mb);
    } else if (pt.med_status === "none") {
      const mb = document.createElement("span");
      mb.className = "badge";
      mb.textContent = "No Med";
      head.append(mb);
    }
    if (pt.has_crash) {
      const cb = document.createElement("span");
      cb.className = "badge badge-danger";
      cb.textContent = pt.crash_count > 1 ? `${pt.crash_count} Crashes` : "Crash";
      head.append(cb);
    } else if (pt.has_wear_off) {
      const wb = document.createElement("span");
      wb.className = "badge badge-warn";
      wb.textContent = "Wear-Off";
      head.append(wb);
    }
    tooltip.append(head);

    const metrics = document.createElement("div");
    metrics.className = "chart-tooltip-metrics num";
    const parts = [];
    if (fOn && pt.focus != null) parts.push(`${fLbl} ${fmtMetric(pt.focus)}/3`);
    if (mOn && pt.mood != null) parts.push(`${mLbl} ${fmtMetric(pt.mood)}/3`);
    if (eOn && pt.energy != null) parts.push(`${eLbl} ${fmtMetric(pt.energy)}/3`);
    if (pt.pulse_count) parts.push(`${pt.pulse_count} ${pt.pulse_count === 1 ? "entry" : "entries"}`);
    metrics.textContent = parts.join(" · ") || "Logged day";
    tooltip.append(metrics);

    if (hasOverlay && expDoneSet.has(pt.date)) {
      const expLine = document.createElement("div");
      expLine.className = "chart-tooltip-exp tiny";
      expLine.textContent = expPartialSet.has(pt.date)
        ? `◐ ${overlayExperiment.title} (partial)`
        : `✓ ${overlayExperiment.title}`;
      tooltip.append(expLine);
    }

    if (typeof onSelectDate === "function") {
      const foot = document.createElement("div");
      foot.className = "chart-tooltip-foot";
      const jumpBtn = document.createElement("button");
      jumpBtn.type = "button";
      jumpBtn.className = "inline-link-btn";
      const jumpLabel = document.createElement("span");
      jumpLabel.textContent = "View day's entries";
      jumpBtn.append(jumpLabel, makeUiIcon("arrow-right"));
      jumpBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        onSelectDate(pt.date);
      });
      foot.append(jumpBtn);
      tooltip.append(foot);
    }

    clampTooltipPixels(stage, tooltip, x, width);
  };

  // Interactive hit columns per day with logged data (or experiment check-in)
  const hitLayer = el("g", { class: "chart-hit-layer" });

  series.forEach((pt, idx) => {
    const hasPoint =
      pt.focus != null ||
      pt.mood != null ||
      pt.energy != null ||
      Boolean(pt.med_status) ||
      pt.pulse_count > 0 ||
      (hasOverlay && expDoneSet.has(pt.date));
    if (!hasPoint) return;

    const x = xFor(idx);
    const half = Math.max(8, Math.min(22, colW / 2));
    const rectX = Math.max(padL - 4, x - half);
    const rectW = Math.min(width - padR + 4 - rectX, half * 2);

    const labelParts = [prettyDate(pt.date)];
    if (fOn && pt.focus != null) labelParts.push(`${fLbl} ${pt.focus} of 3`);
    if (mOn && pt.mood != null) labelParts.push(`${mLbl} ${pt.mood} of 3`);
    if (eOn && pt.energy != null) labelParts.push(`${eLbl} ${pt.energy} of 3`);
    if (pt.med_status === "taken" || pt.med_status === "half") labelParts.push("Med day");
    if (pt.has_crash) labelParts.push("Crash logged");
    else if (pt.has_wear_off) labelParts.push("Wearing off logged");
    if (hasOverlay && expDoneSet.has(pt.date)) labelParts.push(`${overlayExperiment.title} done`);

    const hit = el("rect", {
      x: rectX.toFixed(1),
      y: padT - 12,
      width: Math.max(10, rectW).toFixed(1),
      height: height - padT - padB + 16,
      class: "chart-hit-col",
      tabindex: "0",
      role: "button",
      "aria-label": `${labelParts.join(", ")}. Activate to open day's entries.`,
    });

    let lastPointerType = "";
    hit.addEventListener("pointerdown", (ev) => {
      lastPointerType = ev.pointerType || "";
    });
    hit.addEventListener("pointerenter", (ev) => {
      if (ev.pointerType === "mouse") {
        showTooltipFor(idx, { pin: false });
      }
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
      if (typeof onSelectDate === "function") {
        onSelectDate(pt.date);
      } else {
        showTooltipFor(idx, { pin: true });
      }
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

  // Interactive top milestone chips (rendered above hit layer so selecting a pin never opens a day jump)
  if (hasMilestones) {
    const msLayer = el("g", { class: "milestone-chip-layer" });
    let lastRightEdge = padL - 4;
    for (const ms of placedMilestones) {
      const mx = xFor(ms.idx);
      const isSel = Boolean(activeMs && ms.id === activeMs.id);
      const rawTag = String(ms.short_tag || ms.med_name || "Change");
      const tagText = rawTag.length > 18 ? `${rawTag.slice(0, 17)}…` : rawTag;
      const pillW = Math.max(66, Math.min(132, tagText.length * 6.0 + 14));
      let pillX = Math.max(padL, Math.min(width - padR - pillW, mx - pillW / 2));
      if (pillX < lastRightEdge + 4) {
        pillX = Math.min(width - padR - pillW, lastRightEdge + 4);
      }
      lastRightEdge = pillX + pillW;

      const grp = el("g", {
        class: `milestone-pill-btn${isSel ? " is-selected" : ""}`,
        tabindex: "0",
        role: "button",
        "aria-pressed": String(isSel),
        "aria-label": `${prettyDate(ms.effective_date)}: ${ms.title || tagText}. Inspect before and after comparison.`,
      });
      grp.append(
        el("rect", {
          x: pillX.toFixed(1),
          y: 2,
          width: pillW.toFixed(1),
          height: 17,
          rx: 4,
          class: isSel ? "milestone-pill-bg is-selected" : "milestone-pill-bg",
        }),
      );
      grp.append(
        el(
          "text",
          {
            x: (pillX + pillW / 2).toFixed(1),
            y: 13.5,
            "text-anchor": "middle",
            class: isSel ? "milestone-pill-text is-selected" : "milestone-pill-text",
          },
          tagText,
        ),
      );
      const activateMs = (ev) => {
        ev.stopPropagation();
        if (typeof onSelectMilestone === "function") onSelectMilestone(ms.id);
      };
      grp.addEventListener("click", activateMs);
      grp.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") {
          ev.preventDefault();
          activateMs(ev);
        } else if (ev.key === " ") {
          ev.preventDefault();
        }
      });
      grp.addEventListener("keyup", (ev) => {
        if (ev.key === " ") activateMs(ev);
      });
      msLayer.append(grp);
    }
    svg.append(msLayer);
  }

  svg.addEventListener("click", () => {
    if (pinnedIdx !== -1) hideTooltip();
  });
  stage.addEventListener("pointerleave", (ev) => {
    if (ev.pointerType === "mouse" && pinnedIdx === -1) {
      hideTooltip();
    }
  });
  stage.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && activeIdx !== -1) hideTooltip();
  });

  stage.append(svg, tooltip);
  container.append(stage);

  const legend = document.createElement("div");
  legend.className = "chart-legend";
  const legendItems = [];
  if (fOn) legendItems.push(["swatch-focus", fLbl]);
  if (mOn) legendItems.push(["swatch-mood", mLbl]);
  if (showEnergy && eOn) legendItems.push(["swatch-energy", eLbl]);
  legendItems.push(["swatch-med", "Med day"]);
  if (hasAnyDrops) legendItems.push(["swatch-crash", "Crash / wear-off"]);
  if (hasMilestones) legendItems.push(["swatch-pin", "Regimen change"]);
  if (hasOverlay) {
    const shortTitle =
      overlayExperiment.title.length > 26
        ? `${overlayExperiment.title.slice(0, 25)}…`
        : overlayExperiment.title;
    legendItems.push(["swatch-exp", `Exp: ${shortTitle}`]);
  }

  for (const [cls, label] of legendItems) {
    const item = document.createElement("span");
    item.className = "legend-item";
    const sw = document.createElement("span");
    sw.className = `legend-swatch ${cls}`;
    item.append(sw, document.createTextNode(label));
    legend.append(item);
  }
  const hint = document.createElement("span");
  hint.className = "muted tiny";
  hint.style.marginInlineStart = "auto";
  hint.textContent = "Select a day to view entries";
  legend.append(hint);
  container.append(legend);
}

/**
 * Renders the Post-Dose Response Curve SVG across 2-hour post-dose buckets (0–2h … 10h+)
 * with Focus, Mood, optional Energy curves, crash/wear-off markers, and interactive tooltips.
 */
export function renderPostDoseChart(
  container,
  curveData,
  { showEnergy = false, onSelectCrash = null, facetLabels = null } = {},
) {
  container.replaceChildren();
  const fLbl = facetLabels?.focus?.label || "Focus";
  const mLbl = facetLabels?.mood?.label || "Mood";
  const eLbl = facetLabels?.energy?.label || "Energy";
  const fOn = facetLabels?.focus?.enabled !== false;
  const mOn = facetLabels?.mood?.enabled !== false;
  const eOn = facetLabels?.energy?.enabled !== false;
  const buckets = Array.isArray(curveData?.buckets) ? curveData.buckets : [];
  const hasAny = buckets.some(
    (b) => b.focus != null || b.mood != null || (showEnergy && b.energy != null) || b.drop_count > 0,
  );
  if (!curveData?.sufficient && !hasAny) {
    const empty = document.createElement("p");
    empty.className = "muted small-note";
    empty.textContent =
      "Log a dose plus later check-ins on the same day to plot the curve.";
    container.append(empty);
    return;
  }

  const stage = document.createElement("div");
  stage.className = "chart-stage";

  const width = 560;
  const height = 204;
  const padL = 52;
  const padR = 22;
  const padT = 28;
  const padB = 44;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  const svg = el("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "trend-svg",
    role: "img",
    "aria-label": `Post-dose ${fLbl}, ${mLbl}${showEnergy && eOn ? `, and ${eLbl}` : ""} response curve across hours after dose`,
  });

  const yFor = (val) => padT + innerH - ((val - 1) / 2) * innerH;
  const xFor = (idx) =>
    buckets.length <= 1 ? padL + innerW / 2 : padL + ((idx + 0.5) / buckets.length) * innerW;

  const levelLabels = { 3: "High", 2: "Mid", 1: "Low" };
  for (const level of [1, 2, 3]) {
    const y = yFor(level);
    svg.append(
      el("line", {
        x1: padL,
        y1: y,
        x2: width - padR,
        y2: y,
        class: "chart-grid",
      }),
    );
    svg.append(
      el(
        "text",
        {
          x: padL - 10,
          y: y + 4,
          "text-anchor": "end",
          class: "chart-axis-label",
        },
        levelLabels[level],
      ),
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

  const hasAnyDrops = buckets.some((b) => (b.drop_count || 0) > 0);

  // X-axis bucket labels, entry counts, and crash/wear-off markers
  buckets.forEach((b, idx) => {
    const x = xFor(idx);
    svg.append(
      el(
        "text",
        {
          x,
          y: height - 22,
          "text-anchor": "middle",
          class: "chart-axis-label",
        },
        b.label,
      ),
    );
    svg.append(
      el(
        "text",
        {
          x,
          y: height - 8,
          "text-anchor": "middle",
          class: "chart-axis-sub",
        },
        b.count > 0 ? `n=${b.count}` : "—",
      ),
    );

    if (b.drop_count > 0) {
      svg.append(
        el("polygon", {
          points: diamondPoints(x, 12, 4.5),
          class: b.crash_count > 0 ? "chart-crash-marker" : "chart-wearoff-marker",
        }),
      );
      if (b.drop_count > 1) {
        svg.append(
          el(
            "text",
            {
              x: x + 9,
              y: 15,
              "text-anchor": "start",
              class: "chart-drop-count",
            },
            `×${b.drop_count}`,
          ),
        );
      }
    }
  });

  const drawCurve = (key, lineClass, dotClass) => {
    let pathD = "";
    let penDown = false;
    buckets.forEach((b, idx) => {
      const val = b[key];
      if (val == null) {
        penDown = false;
        return;
      }
      const x = xFor(idx);
      const y = yFor(val);
      pathD += `${penDown ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)} `;
      penDown = true;
    });
    if (pathD) {
      svg.append(el("path", { d: pathD.trim(), class: `chart-line ${lineClass}` }));
    }
    buckets.forEach((b, idx) => {
      const val = b[key];
      if (val == null) return;
      svg.append(
        el("circle", {
          cx: xFor(idx),
          cy: yFor(val),
          r: 4.2,
          class: `chart-dot ${dotClass}`,
        }),
      );
    });
  };

  if (showEnergy && eOn) {
    drawCurve("energy", "line-energy", "dot-energy");
  }
  if (fOn) drawCurve("focus", "line-focus", "dot-focus");
  if (mOn) drawCurve("mood", "line-mood", "dot-mood");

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
    const b = buckets[idx];
    if (!b) return;
    activeIdx = idx;
    if (pin) pinnedIdx = idx;

    const x = xFor(idx);
    guideLine.setAttribute("x1", String(x));
    guideLine.setAttribute("x2", String(x));
    guideLine.setAttribute("visibility", "visible");

    tooltip.replaceChildren();
    const head = document.createElement("div");
    head.className = "chart-tooltip-head";
    const title = document.createElement("strong");
    title.textContent = `${b.label} post-dose`;
    head.append(title);
    const cnt = document.createElement("span");
    cnt.className = "badge num";
    cnt.textContent = `${b.count} ${b.count === 1 ? "Entry" : "Entries"}`;
    head.append(cnt);
    tooltip.append(head);

    const metrics = document.createElement("div");
    metrics.className = "chart-tooltip-metrics num";
    const parts = [];
    if (fOn && b.focus != null) parts.push(`${fLbl} ${fmtMetric(b.focus)}/3`);
    if (mOn && b.mood != null) parts.push(`${mLbl} ${fmtMetric(b.mood)}/3`);
    if (eOn && b.energy != null) parts.push(`${eLbl} ${fmtMetric(b.energy)}/3`);
    metrics.textContent = parts.join(" · ") || "No ratings";
    tooltip.append(metrics);

    if (b.drop_count > 0) {
      const dropLine = document.createElement("div");
      dropLine.className = "chart-tooltip-metrics";
      const dParts = [];
      if (b.crash_count > 0) dParts.push(`${b.crash_count} crash`);
      if (b.wear_off_count > 0) dParts.push(`${b.wear_off_count} wearing off`);
      dropLine.textContent = dParts.join(" · ");
      tooltip.append(dropLine);

      if (typeof onSelectCrash === "function") {
        const foot = document.createElement("div");
        foot.className = "chart-tooltip-foot";
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "inline-link-btn";
        const btnLabel = document.createElement("span");
        btnLabel.textContent = "View crash / wear-off entries";
        btn.append(btnLabel, makeUiIcon("arrow-right"));
        btn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          onSelectCrash();
        });
        foot.append(btn);
        tooltip.append(foot);
      }
    }

    clampTooltipPixels(stage, tooltip, x, width);
  };

  const slotW = innerW / Math.max(1, buckets.length);
  const hitLayer = el("g", { class: "chart-hit-layer" });

  buckets.forEach((b, idx) => {
    if (b.count <= 0) return;
    const x = xFor(idx);
    const rectX = Math.max(padL, x - slotW / 2);
    const labelParts = [`${b.label} post-dose`, `${b.count} entries`];
    if (fOn && b.focus != null) labelParts.push(`${fLbl} ${b.focus} of 3`);
    if (mOn && b.mood != null) labelParts.push(`${mLbl} ${b.mood} of 3`);
    if (eOn && b.energy != null) labelParts.push(`${eLbl} ${b.energy} of 3`);
    if (b.drop_count > 0) labelParts.push(`${b.drop_count} crash or wear-off entries`);

    const hit = el("rect", {
      x: rectX.toFixed(1),
      y: 4,
      width: Math.max(20, slotW).toFixed(1),
      height: height - padB + 4,
      class: "chart-hit-col",
      tabindex: "0",
      role: "button",
      "aria-label": labelParts.join(", "),
    });

    let lastPointerType = "";
    hit.addEventListener("pointerdown", (ev) => {
      lastPointerType = ev.pointerType || "";
    });
    hit.addEventListener("pointerenter", (ev) => {
      if (ev.pointerType === "mouse") {
        showTooltipFor(idx, { pin: false });
      }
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
      if (b.drop_count > 0 && typeof onSelectCrash === "function") {
        onSelectCrash();
      } else {
        showTooltipFor(idx, { pin: pinnedIdx !== idx });
      }
    });
    hit.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        if (b.drop_count > 0 && typeof onSelectCrash === "function") onSelectCrash();
        else showTooltipFor(idx, { pin: true });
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
    if (ev.pointerType === "mouse" && pinnedIdx === -1) {
      hideTooltip();
    }
  });
  stage.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && activeIdx !== -1) hideTooltip();
  });

  stage.append(svg, tooltip);
  container.append(stage);

  const legend = document.createElement("div");
  legend.className = "chart-legend";
  const legendItems = [];
  if (fOn) legendItems.push(["swatch-focus", fLbl]);
  if (mOn) legendItems.push(["swatch-mood", mLbl]);
  if (showEnergy && eOn) legendItems.push(["swatch-energy", eLbl]);
  if (hasAnyDrops) legendItems.push(["swatch-crash", "Crash / wear-off"]);

  for (const [cls, label] of legendItems) {
    const item = document.createElement("span");
    item.className = "legend-item";
    const sw = document.createElement("span");
    sw.className = `legend-swatch ${cls}`;
    item.append(sw, document.createTextNode(label));
    legend.append(item);
  }
  if (curveData?.peak_focus_window) {
    const pk = document.createElement("span");
    pk.className = "muted tiny";
    pk.style.marginInlineStart = "auto";
    pk.textContent = `Peak ${fLbl.toLowerCase()}: ${curveData.peak_focus_window} post-dose`;
    legend.append(pk);
  }
  container.append(legend);
}

/* ── FOCUS-1: Today's Day-Arc & Personal Dose Ribbon ─────────────────────── */

export function parsePostDoseWindowHours(label) {
  const txt = String(label || "").trim().toLowerCase();
  if (!txt) return null;
  const plusMatch = txt.match(/^(\d+(?:\.\d+)?)\s*h?\+$/);
  if (plusMatch) {
    const lo = Number(plusMatch[1]);
    return Number.isFinite(lo) ? [lo, lo + 2] : null;
  }
  const rangeMatch = txt.match(/^(\d+(?:\.\d+)?)\s*[–-]\s*(\d+(?:\.\d+)?)\s*h?$/);
  if (rangeMatch) {
    const lo = Number(rangeMatch[1]);
    const hi = Number(rangeMatch[2]);
    return Number.isFinite(lo) && Number.isFinite(hi) && hi > lo ? [lo, hi] : null;
  }
  return null;
}

export function pulseClockHour(pulse) {
  const tl = String(pulse?.time_label || "").trim();
  if (tl.includes(":")) {
    const [hh, mm] = tl.split(":").map(Number);
    if (Number.isFinite(hh) && hh >= 0 && hh <= 23) {
      return hh + (Number.isFinite(mm) ? Math.max(0, Math.min(59, mm)) / 60 : 0);
    }
  }
  if (pulse?.occurred_at) {
    const dt = new Date(pulse.occurred_at);
    if (!Number.isNaN(dt.getTime())) {
      return dt.getHours() + dt.getMinutes() / 60;
    }
  }
  return null;
}

function fmtCompactHour(hFloat) {
  const totalMins = Math.round(hFloat * 60);
  const hh = Math.floor(totalMins / 60) % 24;
  const mm = totalMins % 60;
  const ampm = hh >= 12 ? "p" : "a";
  const h12 = hh % 12 || 12;
  return mm === 0 ? `${h12}${ampm}` : `${h12}:${String(mm).padStart(2, "0")}${ampm}`;
}

function fmtHour12Label(hInt) {
  const hh = ((hInt % 24) + 24) % 24;
  const ampm = hh >= 12 ? "PM" : "AM";
  const h12 = hh % 12 || 12;
  return `${h12}:00 ${ampm}`;
}

function extractDoseShortLabel(medName) {
  const clean = String(medName || "").trim();
  if (!clean) return "Dose";
  const doseMatch = clean.match(/(\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu))/i);
  if (doseMatch) return doseMatch[1].replace(/\s+/g, "");
  return clean.length > 10 ? clean.slice(0, 10) : clean;
}

/**
 * Renders the zero-schema waking-day Day-Arc SVG ribbon on the Log tab.
 * Strictly empirical: peak and wear-off zones render only when derived from
 * the user's own post_dose_curve / crash_fingerprint / avg_hours_to_drop logs.
 */
export function renderDayArcRibbon(
  container,
  {
    pulses = [],
    isToday = true,
    nowHour = null,
    postDoseCurve = null,
    crashFingerprint = null,
    avgHoursToDrop = null,
    facetLabels = null,
    medications = [],
    selectedPulseId = "",
    selectedBackfillHour = null,
    onSelectPulse = null,
    onSelectBackfillHour = null,
  } = {},
) {
  container.replaceChildren();
  const fLbl = facetLabels?.focus?.label || "Focus";
  const mLbl = facetLabels?.mood?.label || "Mood";
  const eLbl = facetLabels?.energy?.label || "Energy";
  const fOn = facetLabels?.focus?.enabled !== false;
  const mOn = facetLabels?.mood?.enabled !== false;
  const eOn = facetLabels?.energy?.enabled !== false;
  const plotEnergy = !fOn && !mOn && eOn;

  const medById = new Map((medications || []).map((m) => [m.id, m]));

  const plotted = [];
  const rawDoseAnchors = [];
  for (const p of pulses || []) {
    const hr = pulseClockHour(p);
    if (hr == null) continue;
    const mevs = Array.isArray(p.med_events) && p.med_events.length
      ? p.med_events
      : p.med_event
        ? [{ med_id: p.med_id || "", med_name: p.med_name || "", med_type: "", event: p.med_event }]
        : [];
    const hasCrash =
      mevs.some((e) => e.event === "crash") || (Array.isArray(p.tags) && p.tags.includes("crash"));
    const hasWearOff = mevs.some((e) => e.event === "wearing_off");
    plotted.push({ pulse: p, hour: hr, mevs, hasCrash, hasWearOff });

    for (const ev of mevs) {
      if (ev.event !== "took_med") continue;
      const medObj = ev.med_id ? medById.get(ev.med_id) : null;
      const isStim =
        String(ev.med_type || medObj?.med_type || "").toLowerCase() === "stimulant";
      rawDoseAnchors.push({
        hour: hr,
        medName: ev.med_name || "",
        shortDose: extractDoseShortLabel(ev.med_name || medObj?.dose || medObj?.name || ""),
        isStim,
        pulseId: p.id,
      });
    }
  }
  plotted.sort((a, b) => a.hour - b.hour);
  rawDoseAnchors.sort((a, b) => a.hour - b.hour);

  // Merge doses taken within 20 minutes into one clean vertical anchor
  const doseAnchors = [];
  for (const da of rawDoseAnchors) {
    const last = doseAnchors[doseAnchors.length - 1];
    if (last && Math.abs(da.hour - last.hour) <= 0.34) {
      last.count += 1;
      last.isStim = last.isStim || da.isStim;
      last.label = `${fmtCompactHour(last.hour)} · ${last.count} meds`;
    } else {
      doseAnchors.push({
        hour: da.hour,
        count: 1,
        isStim: da.isStim,
        label: `${fmtCompactHour(da.hour)} · ${da.shortDose}`,
      });
    }
  }

  let startH = 6;
  let endH = 22;
  for (const item of plotted) {
    if (item.hour < startH) startH = Math.max(0, Math.floor(item.hour));
    if (item.hour > endH) endH = Math.min(24, Math.ceil(item.hour));
  }
  if (isToday && nowHour != null && Number.isFinite(nowHour)) {
    if (nowHour < startH) startH = Math.max(0, Math.floor(nowHour));
    if (nowHour > endH) endH = Math.min(24, Math.ceil(nowHour));
  }
  // Keep even span for tidy 2h tick spacing
  if ((endH - startH) % 2 !== 0) {
    if (endH < 24) endH += 1;
    else if (startH > 0) startH -= 1;
  }

  const primaryDose = doseAnchors.find((d) => d.isStim) || doseAnchors[0] || null;

  let peakBand = null;
  let dropBand = null;
  if (primaryDose) {
    const peakHrs =
      postDoseCurve?.sufficient && postDoseCurve?.peak_focus_window
        ? parsePostDoseWindowHours(postDoseCurve.peak_focus_window)
        : null;
    if (peakHrs) {
      const p1 = Math.max(startH, primaryDose.hour + peakHrs[0]);
      const p2 = Math.min(endH, primaryDose.hour + peakHrs[1]);
      if (p2 > p1 + 0.15) {
        peakBand = {
          lo: p1,
          hi: p2,
          relLabel: postDoseCurve.peak_focus_window,
          label: `Peak (+${postDoseCurve.peak_focus_window})`,
        };
      }
    }

    const dropHrs =
      crashFingerprint?.has_signal && crashFingerprint?.typical_post_dose_window
        ? parsePostDoseWindowHours(crashFingerprint.typical_post_dose_window)
        : null;
    if (dropHrs) {
      const d1 = Math.max(startH, primaryDose.hour + dropHrs[0]);
      const d2 = Math.min(endH, primaryDose.hour + dropHrs[1]);
      if (d2 > d1 + 0.15) {
        dropBand = {
          lo: d1,
          hi: d2,
          relLabel: crashFingerprint.typical_post_dose_window,
          label: `Typical drop (+${crashFingerprint.typical_post_dose_window})`,
        };
      }
    } else if (avgHoursToDrop != null && Number.isFinite(Number(avgHoursToDrop)) && Number(avgHoursToDrop) >= 1) {
      const avgH = Number(avgHoursToDrop);
      const d1 = Math.max(startH, primaryDose.hour + Math.max(0.5, avgH - 1));
      const d2 = Math.min(endH, primaryDose.hour + avgH + 1);
      if (d2 > d1 + 0.15) {
        dropBand = {
          lo: d1,
          hi: d2,
          relLabel: `~${avgH.toFixed(1)}h`,
          label: `Typical drop (~${avgH.toFixed(1)}h)`,
        };
      }
    }
  }

  const W = 680;
  const H = 128;
  const padL = 36;
  const padR = 16;
  const padT = 24;
  const padB = 26;
  const innerW = W - padL - padR;
  const innerH = H - padT - padB;
  const xFor = (hr) => padL + ((hr - startH) / Math.max(1, endH - startH)) * innerW;
  const yFor = (val) => padT + innerH - ((val - 1) / 2) * innerH;

  const svg = el("svg", {
    viewBox: `0 0 ${W} ${H}`,
    class: "arc-svg",
    role: "img",
    "aria-label": `Waking-day timeline from ${fmtHour12Label(startH)} to ${fmtHour12Label(endH)} with ${plotted.length} logged ${plotted.length === 1 ? "entry" : "entries"}`,
  });

  // Empirical Peak & Drop bands (strictly derived from user's own historical logs)
  if (peakBand) {
    const px1 = xFor(peakBand.lo);
    const px2 = xFor(peakBand.hi);
    svg.append(
      el("rect", {
        x: px1.toFixed(1),
        y: padT,
        width: (px2 - px1).toFixed(1),
        height: innerH,
        rx: 4,
        class: "arc-peak-band",
      }),
    );
    if (px2 - px1 >= 44) {
      svg.append(
        el(
          "text",
          {
            x: ((px1 + px2) / 2).toFixed(1),
            y: padT - 7,
            "text-anchor": "middle",
            class: "arc-band-lbl arc-band-lbl-accent",
          },
          peakBand.label,
        ),
      );
    }
  }

  if (dropBand) {
    const dx1 = xFor(dropBand.lo);
    const dx2 = xFor(dropBand.hi);
    svg.append(
      el("rect", {
        x: dx1.toFixed(1),
        y: padT,
        width: (dx2 - dx1).toFixed(1),
        height: innerH,
        rx: 4,
        class: "arc-drop-band",
      }),
    );
    if (dx2 - dx1 >= 44) {
      svg.append(
        el(
          "text",
          {
            x: ((dx1 + dx2) / 2).toFixed(1),
            y: padT - 7,
            "text-anchor": "middle",
            class: "arc-band-lbl arc-band-lbl-warm",
          },
          dropBand.label,
        ),
      );
    }
  }

  // Horizontal guide lines for 1 / 2 / 3
  const yLabels = { 3: "High", 2: "Mid", 1: "Low" };
  for (const lv of [1, 2, 3]) {
    const y = yFor(lv);
    svg.append(
      el("line", {
        x1: padL,
        y1: y,
        x2: W - padR,
        y2: y,
        class: lv === 1 ? "arc-baseline" : "arc-grid-line",
      }),
    );
    svg.append(
      el(
        "text",
        {
          x: padL - 7,
          y: y + 3.5,
          "text-anchor": "end",
          class: "arc-y-text",
        },
        yLabels[lv],
      ),
    );
  }

  // Clickable 1-hour backfill slots
  for (let h = startH; h < endH; h += 1) {
    const x1 = xFor(h);
    const x2 = xFor(h + 1);
    const isSelSlot = selectedBackfillHour === h;
    const slot = el("rect", {
      x: x1.toFixed(1),
      y: padT,
      width: (x2 - x1).toFixed(1),
      height: innerH,
      class: `arc-slot-hit${isSelSlot ? " is-selected" : ""}`,
      tabindex: "0",
      role: "button",
      "aria-pressed": String(isSelSlot),
      "aria-label": `Backfill entry at ${fmtHour12Label(h)}`,
    });
    const activateSlot = () => {
      if (typeof onSelectBackfillHour === "function") onSelectBackfillHour(h);
    };
    slot.addEventListener("click", activateSlot);
    slot.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        activateSlot();
      } else if (ev.key === " ") {
        ev.preventDefault();
      }
    });
    slot.addEventListener("keyup", (ev) => {
      if (ev.key === " ") activateSlot();
    });
    svg.append(slot);
  }

  // 2-hour x-axis ticks
  for (let h = startH; h <= endH; h += 2) {
    const x = xFor(h);
    const lbl = h === 0 || h === 24 ? "12a" : h === 12 ? "12p" : h < 12 ? `${h}a` : `${h - 12}p`;
    svg.append(el("line", { x1: x, y1: padT + innerH, x2: x, y2: padT + innerH + 4, class: "arc-baseline" }));
    svg.append(el("text", { x, y: H - 7, "text-anchor": "middle", class: "arc-axis-text" }, lbl));
  }

  // Dose anchor pin(s)
  for (const da of doseAnchors) {
    const dx = xFor(da.hour);
    svg.append(el("line", { x1: dx.toFixed(1), y1: padT - 4, x2: dx.toFixed(1), y2: padT + innerH, class: "arc-dose-line" }));
    svg.append(el("circle", { cx: dx.toFixed(1), cy: padT + innerH, r: 4.5, class: "arc-dose-dot" }));
    const clampedX = Math.max(padL + 34, Math.min(W - padR - 34, dx));
    svg.append(
      el(
        "text",
        {
          x: clampedX.toFixed(1),
          y: padT - 8,
          "text-anchor": "middle",
          class: "arc-band-lbl arc-band-lbl-accent",
        },
        da.label,
      ),
    );
  }

  // Live "NOW" vertical dashed marker when viewing today
  if (isToday && nowHour != null && Number.isFinite(nowHour)) {
    const clampedNow = Math.max(startH, Math.min(endH, nowHour));
    const nx = xFor(clampedNow);
    svg.append(el("line", { x1: nx.toFixed(1), y1: padT, x2: nx.toFixed(1), y2: padT + innerH, class: "arc-now-line" }));
    const pillX = Math.max(padL, Math.min(W - padR - 32, nx - 16));
    svg.append(
      el("rect", {
        x: pillX.toFixed(1),
        y: padT + innerH + 2,
        width: 32,
        height: 13,
        rx: 3,
        class: "arc-now-pill-bg",
      }),
    );
    svg.append(
      el(
        "text",
        {
          x: (pillX + 16).toFixed(1),
          y: padT + innerH + 11.5,
          "text-anchor": "middle",
          class: "arc-now-pill-text",
        },
        "NOW",
      ),
    );
  }

  // Hairline connecting paths for Focus, Mood (or Energy if both disabled)
  if (fOn) {
    const ratedFocus = plotted.filter((item) => item.pulse.focus != null);
    if (ratedFocus.length >= 2) {
      const d = ratedFocus
        .map((item, i) => `${i === 0 ? "M" : "L"}${xFor(item.hour).toFixed(1)},${yFor(item.pulse.focus).toFixed(1)}`)
        .join(" ");
      svg.append(el("path", { d, class: "arc-path-focus" }));
    }
  }
  if (mOn) {
    const ratedMood = plotted.filter((item) => item.pulse.mood != null);
    if (ratedMood.length >= 2) {
      const d = ratedMood
        .map((item, i) => `${i === 0 ? "M" : "L"}${xFor(item.hour).toFixed(1)},${(yFor(item.pulse.mood) + 3).toFixed(1)}`)
        .join(" ");
      svg.append(el("path", { d, class: "arc-path-mood" }));
    }
  }
  if (plotEnergy) {
    const ratedEnergy = plotted.filter((item) => item.pulse.energy != null);
    if (ratedEnergy.length >= 2) {
      const d = ratedEnergy
        .map((item, i) => `${i === 0 ? "M" : "L"}${xFor(item.hour).toFixed(1)},${yFor(item.pulse.energy).toFixed(1)}`)
        .join(" ");
      svg.append(el("path", { d, class: "arc-path-energy" }));
    }
  }

  // Plotted pips + crash diamonds + touch-friendly hit circles
  let hasAnyDrops = false;
  for (const item of plotted) {
    const p = item.pulse;
    const px = xFor(item.hour);
    const isSel = p.id === selectedPulseId;
    const sameFM = fOn && mOn && p.focus != null && p.mood != null && p.focus === p.mood;
    let anchorY = padT + innerH - 6;

    if (item.hasCrash || item.hasWearOff) {
      hasAnyDrops = true;
      const dy = padT + 8;
      svg.append(
        el("polygon", {
          points: diamondPoints(px, dy, isSel ? 5.2 : 4.2),
          class: item.hasCrash ? "chart-crash-marker" : "chart-wearoff-marker",
        }),
      );
      anchorY = dy;
    }

    if (mOn && p.mood != null) {
      const my = yFor(p.mood) + (sameFM ? 4 : 0);
      svg.append(el("circle", { cx: px.toFixed(1), cy: my.toFixed(1), r: isSel ? 5.5 : 4.5, class: "arc-dot-mood" }));
      anchorY = my;
    }
    if (fOn && p.focus != null) {
      const fy = yFor(p.focus) - (sameFM ? 4 : 0);
      svg.append(el("circle", { cx: px.toFixed(1), cy: fy.toFixed(1), r: isSel ? 6 : 5, class: "arc-dot-focus" }));
      anchorY = fy;
    } else if (plotEnergy && p.energy != null) {
      const ey = yFor(p.energy);
      svg.append(el("circle", { cx: px.toFixed(1), cy: ey.toFixed(1), r: isSel ? 6 : 5, class: "arc-dot-energy" }));
      anchorY = ey;
    }

    if (isSel) {
      svg.append(
        el("circle", {
          cx: px.toFixed(1),
          cy: anchorY.toFixed(1),
          r: 9.5,
          class: "arc-pip-ring",
        }),
      );
    }

    const parts = [fmtCompactHour(item.hour)];
    if (fOn && p.focus != null) parts.push(`${fLbl} ${p.focus}`);
    if (mOn && p.mood != null) parts.push(`${mLbl} ${p.mood}`);
    if (plotEnergy && p.energy != null) parts.push(`${eLbl} ${p.energy}`);
    if (item.hasCrash) parts.push("Crash");
    else if (item.hasWearOff) parts.push("Wearing off");

    const hit = el("circle", {
      cx: px.toFixed(1),
      cy: anchorY.toFixed(1),
      r: 15,
      class: "arc-pip-hit",
      tabindex: "0",
      role: "button",
      "aria-pressed": String(isSel),
      "aria-label": `Inspect entry at ${parts.join(", ")}`,
    });
    const activatePip = (ev) => {
      ev.stopPropagation();
      if (typeof onSelectPulse === "function") onSelectPulse(p.id);
    };
    hit.addEventListener("click", activatePip);
    hit.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        activatePip(ev);
      } else if (ev.key === " ") {
        ev.preventDefault();
      }
    });
    hit.addEventListener("keyup", (ev) => {
      if (ev.key === " ") activatePip(ev);
    });
    svg.append(hit);
  }

  container.append(svg);

  return {
    hasDose: Boolean(primaryDose),
    primaryDoseHour: primaryDose ? primaryDose.hour : null,
    peakBand,
    dropBand,
    hasAnyDrops,
    plotEnergy,
    startH,
    endH,
    plottedCount: plotted.length,
  };
}

/* ── FOCUS-3: One-Page Clinical Flowsheet Small-Multiples & Compact Curve ── */

/**
 * Renders the Powsner-Tufte synchronized small-multiples SVG sharing a single
 * horizontal date axis across daily ratings, crash markers, medication adherence
 * barcodes, and active/kept habit check-in ticks.
 */
export function renderClinicalSmallMultiples(
  container,
  {
    series = [],
    byMedication = [],
    experiments = [],
    milestones = [],
    facetLabels = null,
    onSelectDay = null,
  } = {},
) {
  container.replaceChildren();
  const data = Array.isArray(series) ? series : [];
  if (!data.length) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "No entries logged in this timeframe.";
    container.append(p);
    return null;
  }

  const fLbl = facetLabels?.focus?.label || "Focus";
  const mLbl = facetLabels?.mood?.label || "Mood";
  const eLbl = facetLabels?.energy?.label || "Energy";
  const fOn = facetLabels?.focus?.enabled !== false;
  const mOn = facetLabels?.mood?.enabled !== false;
  const eOn = facetLabels?.energy?.enabled !== false;
  const plotEnergy = !fOn && !mOn && eOn;

  const medRails = (Array.isArray(byMedication) ? byMedication : []).slice(0, 4).map((bm, idx) => ({
    kind: /** @type {"med"} */ ("med"),
    key: bm.med_name,
    label: bm.med_name.length > 14 ? `${bm.med_name.slice(0, 13)}…` : bm.med_name,
    fullLabel: bm.med_name,
    matchLower: String(bm.med_name || "").toLowerCase(),
    secondary: idx > 0,
  }));

  const habitRails = (Array.isArray(experiments) ? experiments : [])
    .filter((e) => (e.status === "playbook" || e.status === "active") && Array.isArray(e.done_dates) && e.done_dates.length > 0)
    .slice(0, 2)
    .map((e) => ({
      kind: /** @type {"habit"} */ ("habit"),
      key: e.id,
      label: e.title.length > 14 ? `${e.title.slice(0, 13)}…` : e.title,
      fullLabel: e.title,
      doneSet: new Set(e.done_dates || []),
      partialSet: new Set(e.partial_dates || []),
    }));

  const rails = [...medRails, ...habitRails];
  const msByDate = new Map();
  for (const ms of Array.isArray(milestones) ? milestones : []) {
    const d = String(ms.effective_date || "").slice(0, 10);
    if (d) msByDate.set(d, ms);
  }

  const W = 740;
  const padL = 104;
  const padR = 14;
  const innerW = W - padL - padR;
  const yTop = 20;
  const yBot = 78;
  const railsStartY = 96;
  const railPitch = 17;
  const railsBottomY = rails.length ? railsStartY + rails.length * railPitch : yBot + 14;
  const H = railsBottomY + 22;

  const xFor = (i) => padL + ((i + 0.5) / Math.max(1, data.length)) * innerW;
  const yFor = (v) => yBot - ((v - 1) / 2) * (yBot - yTop);
  const colW = innerW / Math.max(1, data.length);
  const barW = Math.max(2.5, Math.min(18, colW - 2.5));

  const svg = el("svg", {
    viewBox: `0 0 ${W} ${H}`,
    class: "sm-svg",
    role: "img",
    "aria-label": `Synchronized ${data.length}-day flowsheet aligning daily ${fLbl} and ${mLbl} ratings with ${medRails.length} medications and ${habitRails.length} habits`,
  });

  // Top rating panel label & horizontal guides
  const topTitle = plotEnergy
    ? eLbl
    : [fOn ? fLbl : "", mOn ? mLbl : ""].filter(Boolean).join(" / ");
  svg.append(el("text", { x: 4, y: 38, class: "sm-lbl" }, topTitle || "Ratings"));
  svg.append(el("text", { x: 4, y: 51, class: "sm-axis" }, "(1–3 scale)"));
  for (const lv of [1, 2, 3]) {
    const y = yFor(lv);
    svg.append(el("line", { x1: padL, y1: y, x2: W - padR, y2: y, class: "sm-grid" }));
  }

  // Titration vertical dashed lines spanning across ratings + rails
  let lastMsLabelX = padL - 10;
  data.forEach((pt, idx) => {
    const ms = msByDate.get(pt.date);
    if (!ms) return;
    const x = xFor(idx);
    svg.append(
      el("line", {
        x1: x.toFixed(1),
        y1: 12,
        x2: x.toFixed(1),
        y2: railsBottomY - 2,
        class: "sm-milestone-line",
      }),
    );
    const shortTxt = String(ms.short_tag || ms.med_name || "Change").slice(0, 18);
    const lblX = Math.max(lastMsLabelX + 8, Math.min(W - padR - shortTxt.length * 5.2, x + 3));
    if (lblX + 30 <= W - padR) {
      svg.append(
        el(
          "text",
          {
            x: lblX.toFixed(1),
            y: 11,
            class: "sm-milestone-lbl",
          },
          shortTxt,
        ),
      );
      lastMsLabelX = lblX + shortTxt.length * 5.3;
    }
  });

  // Rating polylines (segmented cleanly across missing days)
  const drawSeriesPath = (key, cls, yOffset = 0) => {
    let dStr = "";
    let down = false;
    data.forEach((pt, i) => {
      const val = pt[key];
      if (val == null) {
        down = false;
        return;
      }
      dStr += `${down ? "L" : "M"}${xFor(i).toFixed(1)},${(yFor(val) + yOffset).toFixed(1)} `;
      down = true;
    });
    if (dStr) svg.append(el("path", { d: dStr.trim(), class: cls }));
  };

  if (fOn) drawSeriesPath("focus", "sm-line-f", 0);
  if (mOn) drawSeriesPath("mood", "sm-line-m", 0);
  if (plotEnergy) drawSeriesPath("energy", "sm-line-e", 0);

  // Crash / wear-off diamonds along bottom of rating plot
  data.forEach((pt, i) => {
    const x = xFor(i);
    if (pt.has_crash || pt.has_wear_off) {
      const cy = yBot + 7;
      svg.append(
        el("polygon", {
          points: diamondPoints(x, cy, 3.4),
          class: pt.has_crash ? "chart-crash-marker" : "chart-wearoff-marker",
        }),
      );
    }
  });

  // Stacked medication & habit barcode rails
  rails.forEach((rail, rIdx) => {
    const y = railsStartY + rIdx * railPitch;
    svg.append(el("text", { x: 4, y: y + 9, class: "sm-lbl" }, rail.label));
    data.forEach((pt, i) => {
      const x = xFor(i) - barW / 2;
      let cellClass = "sm-bar-empty";
      if (rail.kind === "med") {
        const taken = (pt.med_names_taken || []).some(
          (n) => String(n).toLowerCase() === rail.matchLower,
        );
        const skipped =
          !taken &&
          (pt.skipped_med_names || []).some((n) => String(n).toLowerCase() === rail.matchLower);
        cellClass = taken
          ? rail.secondary
            ? "sm-bar-med-alt"
            : "sm-bar-med"
          : skipped
            ? "sm-bar-skip"
            : "sm-bar-empty";
      } else {
        cellClass = rail.doneSet.has(pt.date)
          ? rail.partialSet.has(pt.date)
            ? "sm-bar-habit-partial"
            : "sm-bar-habit"
          : "sm-bar-empty";
      }
      svg.append(
        el("rect", {
          x: x.toFixed(1),
          y,
          width: barW.toFixed(1),
          height: 11,
          rx: 2,
          class: cellClass,
        }),
      );
    });
  });

  // X-axis date ticks + interactive day columns
  const step = Math.max(1, Math.ceil(data.length / 6));
  const lastIdx = data.length - 1;
  let defaultDetail = null;

  const buildDayDetail = (pt) => {
    const ms = msByDate.get(pt.date) || null;
    const railStatuses = rails.map((rail) => {
      if (rail.kind === "med") {
        const taken = (pt.med_names_taken || []).some(
          (n) => String(n).toLowerCase() === rail.matchLower,
        );
        const skipped =
          !taken &&
          (pt.skipped_med_names || []).some((n) => String(n).toLowerCase() === rail.matchLower);
        return { label: rail.fullLabel, status: taken ? "Took" : skipped ? "Skipped" : "—" };
      }
      const done = rail.doneSet.has(pt.date);
      const partial = rail.partialSet.has(pt.date);
      return { label: rail.fullLabel, status: done ? (partial ? "Partial" : "Done") : "—" };
    });
    return { point: pt, milestone: ms, railStatuses };
  };

  data.forEach((pt, i) => {
    const isEdge = i === 0 || i === lastIdx;
    const isTick = i % step === 0 && lastIdx - i >= Math.ceil(step / 2);
    if (isEdge || isTick) {
      svg.append(
        el(
          "text",
          {
            x: xFor(i).toFixed(1),
            y: H - 5,
            "text-anchor": "middle",
            class: "sm-axis",
          },
          shortDate(pt.date),
        ),
      );
    }

    const detail = buildDayDetail(pt);
    if (
      pt.focus != null ||
      pt.mood != null ||
      pt.energy != null ||
      pt.pulse_count > 0 ||
      detail.milestone
    ) {
      defaultDetail = detail;
    }

    const hit = el("rect", {
      x: (xFor(i) - colW / 2).toFixed(1),
      y: 12,
      width: colW.toFixed(1),
      height: railsBottomY - 12,
      class: "sm-hover-col",
      tabindex: "0",
      role: "button",
      "aria-label": `Inspect ${prettyDate(pt.date)}`,
    });
    const notify = () => {
      if (typeof onSelectDay === "function") onSelectDay(detail);
    };
    hit.addEventListener("pointerenter", (ev) => {
      if (ev.pointerType === "mouse") notify();
    });
    hit.addEventListener("focus", notify);
    hit.addEventListener("click", notify);
    hit.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        notify();
      } else if (ev.key === " ") {
        ev.preventDefault();
      }
    });
    hit.addEventListener("keyup", (ev) => {
      if (ev.key === " ") notify();
    });
    svg.append(hit);
  });

  container.append(svg);
  return defaultDetail || buildDayDetail(data[data.length - 1]);
}

/**
 * Renders the compact Post-Dose Response Curve SVG inside Zone 3 of the
 * One-Page Visual Clinical Flowsheet.
 */
export function renderCompactPostDoseChart(container, curveData, { facetLabels = null } = {}) {
  container.replaceChildren();
  const buckets = Array.isArray(curveData?.buckets) ? curveData.buckets : [];
  const hasAny = buckets.some((b) => b.focus != null || b.mood != null || b.drop_count > 0);
  if (!hasAny) return false;

  const fOn = facetLabels?.focus?.enabled !== false;
  const mOn = facetLabels?.mood?.enabled !== false;
  const eOn = facetLabels?.energy?.enabled !== false;
  const plotEnergy = !fOn && !mOn && eOn;

  const W = 340;
  const H = 116;
  const padL = 28;
  const padR = 12;
  const padT = 18;
  const padB = 22;
  const innerW = W - padL - padR;
  const innerH = H - padT - padB;
  const xFor = (i) => padL + ((i + 0.5) / Math.max(1, buckets.length)) * innerW;
  const yFor = (v) => padT + innerH - ((v - 1) / 2) * innerH;

  const svg = el("svg", {
    viewBox: `0 0 ${W} ${H}`,
    class: "mini-pdc-svg",
    role: "img",
    "aria-label": "Compact post-dose response curve across 2-hour buckets",
  });

  for (const lv of [1, 2, 3]) {
    const y = yFor(lv);
    svg.append(el("line", { x1: padL, y1: y, x2: W - padR, y2: y, class: "sm-grid" }));
    svg.append(el("text", { x: padL - 6, y: y + 3, "text-anchor": "end", class: "sm-axis" }, String(lv)));
  }

  // Highlight bucket with the highest drop count in warm tint
  let maxDropIdx = -1;
  let maxDrops = 0;
  buckets.forEach((b, i) => {
    if ((b.drop_count || 0) > maxDrops) {
      maxDrops = b.drop_count;
      maxDropIdx = i;
    }
  });
  if (maxDropIdx >= 0) {
    const bw = innerW / buckets.length;
    svg.append(
      el("rect", {
        x: (xFor(maxDropIdx) - bw / 2).toFixed(1),
        y: padT,
        width: bw.toFixed(1),
        height: innerH,
        rx: 4,
        class: "mini-pdc-drop-zone",
      }),
    );
  }

  const drawPath = (key, cls) => {
    let dStr = "";
    let down = false;
    buckets.forEach((b, i) => {
      if (b[key] == null) {
        down = false;
        return;
      }
      dStr += `${down ? "L" : "M"}${xFor(i).toFixed(1)},${yFor(b[key]).toFixed(1)} `;
      down = true;
    });
    if (dStr) svg.append(el("path", { d: dStr.trim(), class: cls }));
  };

  if (fOn) drawPath("focus", "sm-line-f");
  if (mOn) drawPath("mood", "sm-line-m");
  if (plotEnergy) drawPath("energy", "sm-line-e");

  buckets.forEach((b, i) => {
    const x = xFor(i);
    if (fOn && b.focus != null) {
      svg.append(el("circle", { cx: x.toFixed(1), cy: yFor(b.focus).toFixed(1), r: 3, class: "dot-focus" }));
    }
    if (mOn && b.mood != null) {
      svg.append(el("circle", { cx: x.toFixed(1), cy: yFor(b.mood).toFixed(1), r: 2.5, class: "dot-mood" }));
    }
    if (plotEnergy && b.energy != null) {
      svg.append(el("circle", { cx: x.toFixed(1), cy: yFor(b.energy).toFixed(1), r: 3, class: "dot-energy" }));
    }
    if (b.drop_count > 0) {
      svg.append(
        el("polygon", {
          points: diamondPoints(x - 8, 9, 3),
          class: b.crash_count > 0 ? "chart-crash-marker" : "chart-wearoff-marker",
        }),
      );
      svg.append(
        el(
          "text",
          {
            x: (x - 1).toFixed(1),
            y: 12,
            "text-anchor": "start",
            class: "chart-drop-count",
          },
          `×${b.drop_count}`,
        ),
      );
    }
    svg.append(el("text", { x: x.toFixed(1), y: H - 5, "text-anchor": "middle", class: "sm-axis" }, b.label));
  });

  container.append(svg);
  return true;
}
