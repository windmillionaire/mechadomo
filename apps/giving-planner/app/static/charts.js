const SVG_NS = "http://www.w3.org/2000/svg";

function svgEl(tag, attrs = {}, text = "") {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    el.setAttribute(k, String(v));
  }
  if (text) el.textContent = text;
  return el;
}

export function fmtUsd(value, signed = false) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  const num = Number(value);
  const abs = Math.abs(num);
  const formatted = abs.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: abs >= 1000 ? 0 : 2,
  });
  if (num < 0) return `-${formatted}`;
  if (signed && num > 0) return `+${formatted}`;
  return formatted;
}

export function fmtCompactUsd(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  const num = Number(value);
  const abs = Math.abs(num);
  const sign = num < 0 ? "-" : "";
  if (abs >= 1_000_000_000) return `${sign}$${(abs / 1_000_000_000).toFixed(1)}B`;
  if (abs >= 1_000_000) return `${sign}$${(abs / 1_000_000).toFixed(1)}M`;
  if (abs >= 1_000) return `${sign}$${(abs / 1_000).toFixed(abs >= 100_000 ? 0 : 1)}k`;
  return `${sign}$${abs.toFixed(0)}`;
}

export function fmtExactUsd(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return Number(value).toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function niceBarMax(rawMax) {
  if (rawMax <= 0) return 1000;
  const exp = Math.floor(Math.log10(rawMax));
  const mag = 10 ** exp;
  const norm = rawMax / mag;
  const step = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10;
  return step * mag;
}

function attachChartTooltip(container, triggers) {
  const tip = document.createElement("div");
  tip.className = "chart-tooltip";
  tip.setAttribute("role", "status");
  tip.hidden = true;
  container.style.position = "relative";
  container.append(tip);

  let activeIdx = -1;
  let lastPointerType = "mouse";
  let hideTimer = null;

  const showAt = (idx, anchorEl, lines) => {
    window.clearTimeout(hideTimer);
    activeIdx = idx;
    tip.replaceChildren();
    lines.forEach((line, i) => {
      const div = document.createElement("div");
      div.className = i === 0 ? "strong" : "muted num";
      div.textContent = line;
      tip.append(div);
    });
    tip.hidden = false;
    const cRect = container.getBoundingClientRect();
    const aRect = anchorEl.getBoundingClientRect();
    const tipW = tip.offsetWidth || 160;
    const tipH = tip.offsetHeight || 48;
    const rawLeft = aRect.left - cRect.left + aRect.width / 2 - tipW / 2;
    const clampedLeft = Math.max(6, Math.min(cRect.width - tipW - 6, rawLeft));
    const top = Math.max(6, aRect.top - cRect.top - tipH - 8);
    tip.style.left = `${clampedLeft}px`;
    tip.style.top = `${top}px`;
  };

  const scheduleHide = () => {
    window.clearTimeout(hideTimer);
    hideTimer = window.setTimeout(() => {
      tip.hidden = true;
      activeIdx = -1;
    }, 120);
  };

  tip.addEventListener("mouseenter", () => window.clearTimeout(hideTimer));
  tip.addEventListener("mouseleave", scheduleHide);

  triggers.forEach(({ el, lines }, idx) => {
    el.addEventListener("pointerdown", (e) => {
      lastPointerType = e.pointerType || "mouse";
    });
    el.addEventListener("pointerenter", (e) => {
      if (e.pointerType === "touch") return;
      showAt(idx, el, lines);
    });
    el.addEventListener("pointerleave", (e) => {
      if (e.pointerType === "touch") return;
      scheduleHide();
    });
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      if (activeIdx === idx && !tip.hidden) {
        tip.hidden = true;
        activeIdx = -1;
      } else {
        showAt(idx, el, lines);
      }
    });
    el.addEventListener("focus", () => {
      if (lastPointerType === "touch") return;
      showAt(idx, el, lines);
    });
    el.addEventListener("blur", scheduleHide);
  });

  container.addEventListener("click", () => {
    tip.hidden = true;
    activeIdx = -1;
  });
}

/**
 * Target vs. Actual Cause Allocation Horizontal Bars (with optional Pro-Forma Draft Slate overlay)
 */
export function renderCauseAllocationBars(container, causes, onSelectCause, opts = {}) {
  container.replaceChildren();
  const proMap = opts.proFormaByCause || null;
  const proTotalAdded = Number(opts.proFormaTotalUsd || 0);
  const showProForma = Boolean(proMap && proTotalAdded > 0);
  const baseTotal = (causes || []).reduce((s, c) => s + Number(c.actual_usd || 0), 0);
  const proTotal = baseTotal + (showProForma ? proTotalAdded : 0);

  const visible = (causes || []).filter((c) => {
    const key = c.id || "unassigned";
    const added = showProForma ? Number(proMap.get(key) || 0) : 0;
    return Number(c.actual_usd || 0) > 0 || Number(c.target_pct || 0) > 0 || added > 0;
  });
  if (!visible.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Import Grant History or add grants to compare cause allocation against targets.";
    container.append(p);
    return;
  }

  const rows = visible.map((c) => {
    const key = c.id || "unassigned";
    const baseUsd = Number(c.actual_usd || 0);
    const addedUsd = showProForma ? Number(proMap.get(key) || 0) : 0;
    const beforePct = Number(c.actual_pct || 0);
    const afterPct = showProForma && proTotal > 0 ? ((baseUsd + addedUsd) / proTotal) * 100 : beforePct;
    const targetPct = Number(c.target_pct || 0);
    const driftPct = showProForma ? afterPct - targetPct : Number(c.drift_pct || 0);
    return { c, baseUsd, addedUsd, beforePct, afterPct, targetPct, driftPct };
  });

  const maxPct = Math.max(
    40,
    ...rows.map((r) => Math.max(r.beforePct, r.afterPct, r.targetPct)),
  );
  const list = document.createElement("div");
  list.className = "cause-bars";

  for (const r of rows) {
    const { c, baseUsd, addedUsd, beforePct, afterPct, targetPct, driftPct } = r;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "cause-bar-row";
    btn.title = c.description ? `${c.name}: ${c.description}` : `Filter organizations in ${c.name}`;
    btn.addEventListener("click", () => onSelectCause?.(c.id || "unassigned"));

    const head = document.createElement("div");
    head.className = "cause-bar-head";

    const left = document.createElement("div");
    left.className = "cause-bar-left";
    const titleWrap = document.createElement("span");
    titleWrap.className = "swatch-label";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = c.color || "var(--accent)";
    const nm = document.createElement("strong");
    nm.textContent = c.name;
    titleWrap.append(sw, nm);
    left.append(titleWrap);

    if (Math.abs(driftPct) >= 3) {
      const badge = document.createElement("span");
      const cls = Math.abs(driftPct) >= 12 ? "pill-warn" : "pill-muted";
      badge.className = `pill ${cls} num`;
      badge.textContent = `${driftPct > 0 ? "+" : ""}${driftPct.toFixed(1)} pp`;
      left.append(badge);
    }

    const right = document.createElement("div");
    right.className = "cause-bar-right num";
    const amt = document.createElement("strong");
    amt.textContent = showProForma && addedUsd > 0 ? fmtUsd(baseUsd + addedUsd) : fmtUsd(baseUsd);
    const meta = document.createElement("span");
    meta.className = "muted";
    meta.textContent = showProForma
      ? `${beforePct.toFixed(1)}% → ${afterPct.toFixed(1)}% / target ${targetPct.toFixed(0)}%`
      : `${beforePct.toFixed(1)}% / target ${targetPct.toFixed(0)}%`;
    right.append(amt, meta);
    head.append(left, right);

    const track = document.createElement("div");
    track.className = "cause-bar-track";
    const fill = document.createElement("div");
    fill.className = "cause-bar-fill";
    const solidPct = showProForma ? Math.min(beforePct, afterPct) : beforePct;
    const ratio = Math.max(0, Math.min(1, solidPct / maxPct));
    fill.style.setProperty("--bar-scale", String(ratio));
    fill.style.background = c.color || "var(--accent)";
    track.append(fill);

    if (showProForma && afterPct > beforePct) {
      const addedBar = document.createElement("div");
      addedBar.className = "cause-bar-added";
      addedBar.style.left = `${Math.min(100, (beforePct / maxPct) * 100)}%`;
      addedBar.style.width = `${Math.min(100, ((afterPct - beforePct) / maxPct) * 100)}%`;
      addedBar.style.backgroundColor = c.color || "var(--accent)";
      track.append(addedBar);
    }

    if (targetPct > 0) {
      const marker = document.createElement("div");
      marker.className = "cause-target-marker";
      marker.style.left = `${Math.min(99, (targetPct / maxPct) * 100)}%`;
      marker.title = `Target ${targetPct.toFixed(1)}%`;
      track.append(marker);
    }

    btn.append(head, track);
    list.append(btn);
  }
  container.append(list);
}

/**
 * Interactive SVG Donut Chart for Cause Mix
 */
export function renderCauseDonut(container, causes) {
  container.replaceChildren();
  const active = (causes || []).filter((c) => Number(c.actual_usd || 0) > 0);
  const total = active.reduce((s, c) => s + Number(c.actual_usd || 0), 0);
  if (!active.length || total <= 0) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No granted dollars in this timeframe.";
    container.append(p);
    return;
  }

  const wrap = document.createElement("div");
  wrap.className = "donut-wrap";

  const size = 188;
  const cx = size / 2;
  const cy = size / 2;
  const r = 68;
  const circ = 2 * Math.PI * r;

  const svg = svgEl("svg", {
    viewBox: `0 0 ${size} ${size}`,
    class: "donut-svg",
    role: "img",
    "aria-label": "Giving share by cause bucket",
  });

  svg.append(
    svgEl("circle", {
      cx,
      cy,
      r,
      fill: "none",
      stroke: "var(--surface-2)",
      "stroke-width": 22,
    }),
  );

  let offset = 0;
  const triggers = [];
  for (const c of active) {
    const share = Number(c.actual_usd) / total;
    const dash = Math.max(2, share * circ);
    const seg = svgEl("circle", {
      cx,
      cy,
      r,
      fill: "none",
      stroke: c.color || "var(--accent)",
      "stroke-width": 22,
      "stroke-dasharray": `${dash} ${circ - dash}`,
      "stroke-dashoffset": -offset,
      transform: `rotate(-90 ${cx} ${cy})`,
      class: "chart-interactive",
      tabindex: "0",
      "aria-label": `${c.name}: ${fmtUsd(c.actual_usd)} (${(share * 100).toFixed(1)}%)`,
    });
    svg.append(seg);
    triggers.push({
      el: seg,
      lines: [
        c.name,
        `${fmtUsd(c.actual_usd)} (${(share * 100).toFixed(1)}%)`,
        `Target: ${Number(c.target_pct || 0).toFixed(0)}% · ${c.org_count || 0} org(s)`,
      ],
    });
    offset += dash;
  }

  svg.append(
    svgEl("text", { x: cx, y: cy - 4, "text-anchor": "middle", class: "donut-total num" }, fmtCompactUsd(total)),
  );
  svg.append(
    svgEl("text", { x: cx, y: cy + 14, "text-anchor": "middle", class: "donut-sub" }, "Granted"),
  );

  const legend = document.createElement("ul");
  legend.className = "donut-legend";
  for (const c of active.slice(0, 7)) {
    const li = document.createElement("li");
    const label = document.createElement("span");
    label.className = "swatch-label";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = c.color || "var(--accent)";
    const nm = document.createElement("span");
    nm.textContent = c.name;
    label.append(sw, nm);
    const val = document.createElement("span");
    val.className = "num muted";
    val.textContent = `${Number(c.actual_pct || 0).toFixed(0)}%`;
    li.append(label, val);
    legend.append(li);
  }

  wrap.append(svg, legend);
  container.append(wrap);
  attachChartTooltip(wrap, triggers);
}

/**
 * Interactive Grouped Monthly Bar Chart: DAF Contributions vs. Grants Distributed
 */
export function renderMonthlyFlowChart(container, monthlyTrend, opts = {}) {
  container.replaceChildren();
  const rows = monthlyTrend || [];
  const undatedCount = Number(opts.undatedCount || 0);
  const undatedUsd = Number(opts.undatedUsd || 0);
  const onFixDates = opts.onFixDates;

  if (!rows.length && undatedCount === 0) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Import Grants and Contributions CSVs to chart monthly inflows and grants.";
    container.append(p);
    return;
  }

  const hasDatedContribs = rows.some((r) => Number(r.contributed_usd || 0) > 0);
  const width = 680;
  const height = 225;
  const padL = 54;
  const padR = 24;
  const padT = 18;
  const padB = 34;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const rawMax = Math.max(
    100,
    ...rows.map((r) => Math.max(Number(r.granted_usd || 0), Number(r.contributed_usd || 0))),
  );
  const yMax = niceBarMax(rawMax);

  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "flow-svg",
    role: "img",
    "aria-label": "Monthly DAF contributions versus charity grants",
  });

  // Grid lines & Y-axis labels
  for (let t = 0; t <= 4; t += 1) {
    const frac = t / 4;
    const y = padT + plotH * (1 - frac);
    svg.append(
      svgEl("line", {
        x1: padL,
        y1: y,
        x2: width - padR,
        y2: y,
        stroke: "var(--border)",
        "stroke-dasharray": t === 0 ? "" : "3 3",
        "stroke-width": 1,
      }),
    );
    svg.append(
      svgEl("text", { x: padL - 8, y: y + 4, "text-anchor": "end", class: "chart-axis num" }, fmtCompactUsd(yMax * frac)),
    );
  }

  const slotW = plotW / Math.max(1, rows.length);
  const barW = hasDatedContribs ? Math.max(6, Math.min(18, slotW * 0.34)) : Math.max(10, Math.min(28, slotW * 0.5));
  const labelStep = rows.length > 12 ? 2 : 1;
  const triggers = [];

  rows.forEach((r, idx) => {
    const cx = padL + slotW * idx + slotW / 2;
    const contribTot = Number(r.contributed_usd || 0);
    const granted = Number(r.granted_usd || 0);

    const gH = Math.max(granted > 0 ? 2 : 0, (granted / yMax) * plotH);
    const cH = Math.max(contribTot > 0 ? 2 : 0, (contribTot / yMax) * plotH);

    const grp = svgEl("g", { class: "chart-interactive", tabindex: "0" });

    if (hasDatedContribs && cH > 0) {
      grp.append(
        svgEl("rect", {
          x: cx - barW - 1.5,
          y: padT + plotH - cH,
          width: barW,
          height: cH,
          rx: 2,
          fill: "var(--muted)",
          opacity: "0.48",
        }),
      );
    }

    if (gH > 0) {
      grp.append(
        svgEl("rect", {
          x: hasDatedContribs ? cx + 1.5 : cx - barW / 2,
          y: padT + plotH - gH,
          width: barW,
          height: gH,
          rx: 2,
          fill: "var(--accent)",
        }),
      );
    }

    // Invisible wide hit target for clean hover/tap
    grp.append(
      svgEl("rect", {
        x: cx - slotW / 2,
        y: padT,
        width: slotW,
        height: plotH,
        fill: "transparent",
      }),
    );

    const lines = [r.month, `Grants Out: ${fmtUsd(granted)}`];
    if (hasDatedContribs) lines.push(`DAF Contributions In: ${fmtUsd(contribTot)}`);
    grp.setAttribute("aria-label", lines.join(" — "));
    svg.append(grp);
    triggers.push({ el: grp, lines });

    if (idx % labelStep === 0 || idx === rows.length - 1) {
      const shortLbl = r.month.slice(2);
      svg.append(
        svgEl("text", { x: cx, y: height - 10, "text-anchor": "middle", class: "chart-axis num" }, shortLbl),
      );
    }
  });

  const makeLegendItem = (bg, label, opacity = "") => {
    const wrap = document.createElement("span");
    wrap.className = "swatch-label";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = bg;
    if (opacity) sw.style.opacity = opacity;
    const sp = document.createElement("span");
    sp.textContent = label;
    wrap.append(sw, sp);
    return wrap;
  };
  const legend = document.createElement("div");
  legend.className = "chart-legend";
  if (hasDatedContribs) {
    legend.append(
      makeLegendItem("var(--accent)", "Grants Out"),
      makeLegendItem("var(--muted)", "DAF Contributions In", "0.55"),
    );
  } else {
    legend.append(makeLegendItem("var(--accent)", "Grants Out (Dated)"));
  }

  if (rows.length) {
    container.append(svg, legend);
    attachChartTooltip(container, triggers);
  }

  if (undatedCount > 0) {
    const note = document.createElement("div");
    note.className = "attention-row";
    note.style.marginTop = "0.65rem";
    const left = document.createElement("div");
    left.className = "meta-inline";
    left.style.marginTop = "0";
    const pill = document.createElement("span");
    pill.className = "pill pill-warn";
    pill.style.marginRight = "0.4rem";
    pill.textContent = "Undated Schwab Rows";
    const codeEl = document.createElement("code");
    codeEl.textContent = "01/01/2001";
    left.append(
      pill,
      ` ${undatedCount} contribution(s) (${fmtUsd(undatedUsd)}) had Schwab's `,
      codeEl,
      " placeholder date — counted in KPIs above, omitted from monthly bars until dated (drop a Schwab Brokerage CSV or pick dates inline).",
    );
    note.append(left);
    if (typeof onFixDates === "function") {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-sm";
      btn.textContent = "Set Dates";
      btn.addEventListener("click", onFixDates);
      note.append(btn);
    }
    container.append(note);
  }
}

/**
 * Compact 5-Year IRS Form 990 Financial Trend Chart for Org Detail Modal
 */
export function renderOrg990MiniChart(container, filings) {
  container.replaceChildren();
  const ordered = [...(filings || [])].sort((a, b) => Number(a.tax_year) - Number(b.tax_year));
  if (!ordered.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No Form 990 filings cached yet.";
    container.append(p);
    return;
  }

  const width = 460;
  const height = 148;
  const padL = 52;
  const padR = 18;
  const padT = 14;
  const padB = 26;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const rawMax = Math.max(
    1,
    ...ordered.map((f) =>
      Math.max(Number(f.total_revenue_usd || 0), Number(f.total_expenses_usd || 0), Number(f.net_assets_end_usd || 0)),
    ),
  );
  const yMax = niceBarMax(rawMax);
  const svg = svgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    class: "mini-990-svg",
    role: "img",
    "aria-label": "IRS Form 990 multi-year revenue, expenses, and net assets",
  });

  for (let t = 0; t <= 2; t += 1) {
    const frac = t / 2;
    const y = padT + plotH * (1 - frac);
    svg.append(svgEl("line", { x1: padL, y1: y, x2: width - padR, y2: y, stroke: "var(--border)", "stroke-dasharray": t ? "2 3" : "" }));
    svg.append(svgEl("text", { x: padL - 6, y: y + 4, "text-anchor": "end", class: "chart-axis num" }, fmtCompactUsd(yMax * frac)));
  }

  const slotW = plotW / ordered.length;
  const bw = Math.max(8, Math.min(18, slotW * 0.24));
  const triggers = [];

  ordered.forEach((f, idx) => {
    const cx = padL + slotW * idx + slotW / 2;
    const rev = Number(f.total_revenue_usd || 0);
    const exp = Number(f.total_expenses_usd || 0);
    const net = Math.max(0, Number(f.net_assets_end_usd || 0));

    const grp = svgEl("g", { class: "chart-interactive", tabindex: "0" });
    [
      { val: rev, dx: -bw - 2, color: "var(--accent)" },
      { val: exp, dx: 0, color: "var(--muted)" },
      { val: net, dx: bw + 2, color: "var(--warm)" },
    ].forEach(({ val, dx, color }) => {
      const h = Math.max(val > 0 ? 2 : 0, (val / yMax) * plotH);
      grp.append(
        svgEl("rect", {
          x: cx + dx - bw / 2,
          y: padT + plotH - h,
          width: bw,
          height: h,
          rx: 2,
          fill: color,
          opacity: color === "var(--muted)" ? "0.6" : "0.9",
        }),
      );
    });
    grp.append(svgEl("rect", { x: cx - slotW / 2, y: padT, width: slotW, height: plotH, fill: "transparent" }));
    const resStr = f.months_reserves !== null && f.months_reserves !== undefined ? `${f.months_reserves} mo reserves` : "reserves —";
    const lines = [
      `FY${f.tax_year} (Form ${f.form_type})`,
      `Revenue: ${fmtCompactUsd(rev)} · Expenses: ${fmtCompactUsd(exp)}`,
      `Net Assets: ${fmtCompactUsd(net)} (${resStr})`,
    ];
    grp.setAttribute("aria-label", lines.join(" | "));
    svg.append(grp);
    triggers.push({ el: grp, lines });
    svg.append(svgEl("text", { x: cx, y: height - 8, "text-anchor": "middle", class: "chart-axis num" }, `FY${f.tax_year}`));
  });

  const legend = document.createElement("div");
  legend.className = "chart-legend";
  for (const [bg, label, opacity] of [
    ["var(--accent)", "Revenue", ""],
    ["var(--muted)", "Expenses", "0.6"],
    ["var(--warm)", "Net Assets", ""],
  ]) {
    const wrap = document.createElement("span");
    wrap.className = "swatch-label";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = bg;
    if (opacity) sw.style.opacity = opacity;
    const sp = document.createElement("span");
    sp.textContent = label;
    wrap.append(sw, sp);
    legend.append(wrap);
  }

  container.append(svg, legend);
  attachChartTooltip(container, triggers);
}
