/* 7-Day Forecast & Leitner Maturity stacked-bar insights card for Memory. */

import { state } from "../state.js";

const LEITNER_SERIES = [
  { key: "1", label: "New", series: "1" },
  { key: "2", label: "Learning", series: "3" },
  { key: "3", label: "Growing", series: "4" },
  { key: "4", label: "Mature", series: "2" },
  { key: "5", label: "Mastered", series: "done" },
];

/**
 * Derive a short local weekday label ('Today', 'Mon', ...) with fallback from ISO date.
 * @param {any} bucket
 * @returns {string}
 */
function formatForecastDayLabel(bucket) {
  const explicit = String(bucket?.day_label || "").trim();
  if (explicit) return explicit;
  if (Number(bucket?.day_offset) === 0) return "Today";
  const iso = String(bucket?.date || "").trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) {
    const dt = new Date(`${iso}T12:00:00Z`);
    if (!Number.isNaN(dt.getTime())) {
      return dt.toLocaleDateString(undefined, { weekday: "short", timeZone: "UTC" });
    }
  }
  return `+${Number(bucket?.day_offset || 0)}d`;
}

/**
 * Render the calm 7-day due forecast & Leitner maturity bar into a container.
 * @param {HTMLElement | null} container
 * @param {any} insights
 * @param {() => void} [onSelectDay]
 */
export function renderInsightsCard(container, insights, onSelectDay) {
  if (!container) return;
  container.replaceChildren();
  if (!insights || !insights.counts || insights.counts.total === 0) {
    container.hidden = true;
    return;
  }
  container.hidden = false;

  const forecast = Array.isArray(insights.forecast) ? insights.forecast : [];
  if (state.forecastDayIdx < 0 || state.forecastDayIdx >= forecast.length) {
    state.forecastDayIdx = 0;
  }

  const card = document.createElement("section");
  card.className = "deck-health-card";
  card.setAttribute("aria-label", "7-day review forecast and deck health");

  const top = document.createElement("div");
  top.className = "row-between wrap";
  const kicker = document.createElement("strong");
  kicker.textContent = "7-Day Review Forecast";

  const sel = forecast[state.forecastDayIdx] || forecast[0];
  const detail = document.createElement("span");
  detail.className = "muted tiny num";
  detail.setAttribute("aria-live", "polite");
  if (sel) {
    const overdue = sel.overdue > 0 ? ` (${sel.overdue} overdue)` : "";
    const selLabel = formatForecastDayLabel(sel);
    const tag = sel.day_offset === 0 ? "Today" : `${selLabel} (${sel.date})`;
    detail.textContent = `${tag}: ${sel.count} ${sel.count === 1 ? "card" : "cards"} due${overdue}`;
  }
  top.append(kicker, detail);
  card.append(top);

  if (forecast.length > 0) {
    const maxCount = Math.max(...forecast.map((d) => Number(d.count || 0)), 1);
    const grid = document.createElement("div");
    grid.className = "forecast-grid";
    grid.setAttribute("role", "group");
    grid.setAttribute("aria-label", "Daily due counts");

    forecast.forEach((d, idx) => {
      const count = Number(d.count || 0);
      const dayLabel = formatForecastDayLabel(d);
      const col = document.createElement("button");
      col.type = "button";
      col.className = "forecast-col";
      col.setAttribute("aria-pressed", String(idx === state.forecastDayIdx));
      col.setAttribute("aria-label", `${dayLabel}: ${count} due`);

      const cnt = document.createElement("span");
      cnt.className = `forecast-count num${count === 0 ? " is-zero" : ""}`;
      cnt.textContent = String(count);

      const track = document.createElement("span");
      track.className = "forecast-bar-track";
      const bar = document.createElement("span");
      bar.className = `forecast-bar${count === 0 ? " is-zero" : ""}`;
      bar.style.height = `${count === 0 ? 4 : Math.max(10, Math.round((count / maxCount) * 46))}px`;
      track.append(bar);

      const day = document.createElement("span");
      day.className = "forecast-day";
      day.textContent = dayLabel;

      col.append(cnt, track, day);
      col.addEventListener("click", () => {
        state.forecastDayIdx = idx;
        renderInsightsCard(container, insights, onSelectDay);
        onSelectDay?.();
      });
      grid.append(col);
    });
    card.append(grid);
  }

  const activeCount = Number(insights.counts.active || 0);
  const boxes = insights.leitner_boxes || {};
  if (activeCount > 0) {
    const maturity = document.createElement("div");
    maturity.className = "deck-maturity-section";

    const mHead = document.createElement("div");
    mHead.className = "row-between";
    const mTitle = document.createElement("span");
    mTitle.className = "deck-maturity-title tiny";
    mTitle.textContent = "Maturity";
    const mActive = document.createElement("span");
    mActive.className = "muted tiny num";
    mActive.textContent = `${activeCount} active ${activeCount === 1 ? "card" : "cards"}`;
    mHead.append(mTitle, mActive);

    const bar = document.createElement("div");
    bar.className = "tb-stacked-bar";
    bar.setAttribute(
      "aria-label",
      LEITNER_SERIES.map((s) => `${s.label}: ${Number(boxes[s.key] || 0)}`).join(", "),
    );
    const legend = document.createElement("div");
    legend.className = "tb-stacked-legend";

    for (const s of LEITNER_SERIES) {
      const n = Number(boxes[s.key] || 0);
      if (n <= 0) continue;
      const seg = document.createElement("span");
      seg.className = "tb-stacked-seg";
      seg.dataset.series = s.series;
      seg.style.setProperty("--seg", `${((n / activeCount) * 100).toFixed(2)}%`);
      seg.title = `${s.label}: ${n}`;
      bar.append(seg);

      const item = document.createElement("span");
      item.className = "legend-item tiny num";
      const swatch = document.createElement("span");
      swatch.className = "legend-swatch";
      swatch.dataset.series = s.series;
      swatch.setAttribute("aria-hidden", "true");
      const text = document.createElement("span");
      text.textContent = `${s.label} `;
      const val = document.createElement("strong");
      val.textContent = String(n);
      text.append(val);
      item.append(swatch, text);
      legend.append(item);
    }
    maturity.append(mHead, bar, legend);
    card.append(maturity);
  }

  const metrics = document.createElement("div");
  metrics.className = "deck-metrics-grid num";

  const recallVal =
    insights.recall_30d && insights.recall_30d.total > 0 && insights.recall_30d.rate_pct !== null
      ? `${insights.recall_30d.rate_pct}%`
      : "—";
  const stab = Number(insights.median_stability_days || 0);
  const stabVal = stab > 0 ? `${stab}d` : "—";
  const needsCare = Number(insights.counts.needs_care || 0);
  const paused = Number(insights.counts.paused || 0);

  const statDefs = [
    { value: recallVal, label: "30d recall", tone: "" },
    { value: stabVal, label: "Median stability", tone: "" },
    {
      value: String(needsCare),
      label: paused > 0 ? `Needs care · ${paused} paused` : "Needs care",
      tone: needsCare > 0 ? "is-warn" : "",
    },
  ];

  for (const st of statDefs) {
    const cell = document.createElement("div");
    cell.className = "deck-metric-cell";
    const v = document.createElement("strong");
    if (st.tone) v.className = st.tone;
    v.textContent = st.value;
    const l = document.createElement("span");
    l.textContent = st.label;
    cell.append(v, l);
    metrics.append(cell);
  }
  card.append(metrics);
  container.append(card);
}
