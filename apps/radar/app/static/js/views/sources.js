/* Radar — Recommended-By Source Hit-Rate Index (POLISH-RADAR-3) */

import { scrollIntoViewSafe, sortRows, wireSortableTable } from "toolbox-ui";
import { $ } from "../dom.js";
import { appHooks, state } from "../state.js";

/** @type {ReturnType<typeof wireSortableTable> | null} */
let _sourcesTableCtrl = null;

/**
 * Compute scope-adjusted outcome counts and hit rate for a source row.
 * Pure helper exported for unit testing.
 *
 * @param {Record<string, any>} row
 * @param {"all" | "rated" | "place" | "event" | string} [filter="all"]
 */
export function computeScopedSourceRow(row, filter = "all") {
  const scope = filter === "place" || filter === "event" ? filter : "all";
  let great = Number(row?.great_count || 0);
  let good = Number(row?.good_count || 0);
  let meh = Number(row?.meh_count || 0);
  let bad = Number(row?.bad_count || 0);
  let totalSaved = Number(row?.total_saved || 0);

  if (scope === "place") {
    great = Number(row?.places_great ?? row?.great_count ?? 0);
    good = Number(row?.places_good ?? row?.good_count ?? 0);
    meh = Number(row?.places_meh ?? row?.meh_count ?? 0);
    bad = Number(row?.places_bad ?? row?.bad_count ?? 0);
    totalSaved = Number(row?.places_count ?? totalSaved);
  } else if (scope === "event") {
    great = Number(row?.events_great ?? row?.great_count ?? 0);
    good = Number(row?.events_good ?? row?.good_count ?? 0);
    meh = Number(row?.events_meh ?? row?.meh_count ?? 0);
    bad = Number(row?.events_bad ?? row?.bad_count ?? 0);
    totalSaved = Number(row?.events_count ?? totalSaved);
  }

  const rated = great + good + meh + bad;
  const hitCount = great + good;
  const hitRatePct = rated > 0 ? Math.round((hitCount / rated) * 100) : null;
  const greatRatePct = rated > 0 ? Math.round((great / rated) * 100) : null;

  return {
    source: String(row?.source || ""),
    source_key: String(row?.source_key || ""),
    total_saved: totalSaved,
    places_count: Number(row?.places_count || 0),
    events_count: Number(row?.events_count || 0),
    want_count: Number(row?.want_count || 0),
    passed_count: Number(row?.passed_count || 0),
    rated_count: rated,
    great_count: great,
    good_count: good,
    meh_count: meh,
    bad_count: bad,
    hit_count: hitCount,
    hit_rate_pct: hitRatePct,
    great_rate_pct: greatRatePct,
    sample_hits: Array.isArray(row?.sample_hits) ? row.sample_hits : [],
  };
}

/**
 * Filter and sort source hit-rate rows for a given scope chip.
 * Pure helper exported for unit testing.
 *
 * @param {Record<string, any>[]} rows
 * @param {"all" | "rated" | "place" | "event" | string} [filter="all"]
 */
export function filterSourceHitRateRows(rows, filter = "all") {
  const mode = ["all", "rated", "place", "event"].includes(filter) ? filter : "all";
  const scoped = (rows || [])
    .map((r) => computeScopedSourceRow(r, mode))
    .filter((r) => {
      if (!r.source) return false;
      if (mode === "rated") return r.rated_count > 0;
      if (mode === "place") return r.places_count > 0;
      if (mode === "event") return r.events_count > 0;
      return r.total_saved > 0;
    });

  scoped.sort((a, b) => {
    const aRated = a.rated_count > 0 ? 0 : 1;
    const bRated = b.rated_count > 0 ? 0 : 1;
    if (aRated !== bRated) return aRated - bRated;
    const aHit = a.hit_rate_pct ?? -1;
    const bHit = b.hit_rate_pct ?? -1;
    if (aHit !== bHit) return bHit - aHit;
    const aGreatPct = a.great_rate_pct ?? -1;
    const bGreatPct = b.great_rate_pct ?? -1;
    if (aGreatPct !== bGreatPct) return bGreatPct - aGreatPct;
    if (a.great_count !== b.great_count) return b.great_count - a.great_count;
    if (a.rated_count !== b.rated_count) return b.rated_count - a.rated_count;
    if (a.total_saved !== b.total_saved) return b.total_saved - a.total_saved;
    return a.source.localeCompare(b.source);
  });

  return scoped;
}

/**
 * Format compact outcome shorthand (e.g., "3 Great · 1 Good · 1 Meh").
 * Pure helper exported for unit testing.
 *
 * @param {ReturnType<typeof computeScopedSourceRow>} row
 */
export function formatOutcomeSummary(row) {
  const parts = [];
  if (row.great_count) parts.push(`${row.great_count} Great`);
  if (row.good_count) parts.push(`${row.good_count} Good`);
  if (row.meh_count) parts.push(`${row.meh_count} Meh`);
  if (row.bad_count) parts.push(`${row.bad_count} Bad`);
  if (parts.length) return parts.join(" · ");
  if (row.want_count) return `${row.want_count} saved to try`;
  if (row.passed_count) return `${row.passed_count} passed`;
  return `${row.total_saved} saved`;
}

export function filterByRecommendedSource(sourceName, { preferredMode = "" } = {}) {
  const clean = String(sourceName || "").trim();
  if (!clean) return;

  const allSources = state.tasteSummary?.source_hit_rates || [];
  const match = allSources.find((r) => String(r.source || "").toLowerCase() === clean.toLowerCase());
  let targetMode = preferredMode === "place" || preferredMode === "event" ? preferredMode : state.mode;
  if (match) {
    if (targetMode === "place" && !match.places_count && match.events_count) {
      targetMode = "event";
    } else if (targetMode === "event" && !match.events_count && match.places_count) {
      targetMode = "place";
    }
  }

  appHooks.setMode(targetMode, { clearDiscover: false });
  if (targetMode === "event") {
    state.eventFilters.recommended_by = clean;
    appHooks.renderFacetSelects();
    appHooks.setActiveTab("saved");
    void appHooks.loadEvents();
  } else {
    state.placeFilters.recommended_by = clean;
    state.placeFilters.status = "all";
    document.querySelectorAll("#places-status-toggle button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-place-status") === "all"));
    });
    appHooks.renderFacetSelects();
    appHooks.setPlacesView("list");
    appHooks.setActiveTab("saved");
    void appHooks.loadPlaces();
  }
}

function _buildStackedBar(row) {
  const bar = document.createElement("div");
  bar.className = "tb-stacked-bar source-outcome-bar";
  bar.setAttribute("aria-hidden", "true");
  if (!row.rated_count) return bar;

  const segments = [
    { count: row.great_count, cls: "is-great" },
    { count: row.good_count, cls: "is-good" },
    { count: row.meh_count, cls: "is-meh" },
    { count: row.bad_count, cls: "is-bad" },
  ];
  for (const seg of segments) {
    if (!seg.count) continue;
    const el = document.createElement("span");
    el.className = `tb-stacked-seg source-seg ${seg.cls}`;
    const pct = (seg.count / row.rated_count) * 100;
    el.style.setProperty("--seg", `${pct.toFixed(2)}%`);
    bar.append(el);
  }
  return bar;
}

export function renderSourceHitRateIndex() {
  const section = $("discover-sources-index-section");
  const tbody = $("discover-sources-tbody");
  const tableWrap = $("discover-sources-table-wrap");
  const emptyEl = $("discover-sources-empty");
  const metaEl = $("discover-sources-index-meta");
  if (!section || !tbody) return;

  const rawRows = state.tasteSummary?.source_hit_rates || [];
  if (!rawRows.length) {
    section.hidden = true;
    tbody.replaceChildren();
    return;
  }

  section.hidden = false;
  const activeFilter = state.sourceIndexFilter || "all";
  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#discover-sources-filter-bar button")
  ).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.sourceFilter === activeFilter));
  });

  let rows = filterSourceHitRateRows(rawRows, activeFilter);

  const totalRated = rows.reduce((sum, r) => sum + r.rated_count, 0);
  if (metaEl) {
    metaEl.textContent = `${rows.length} source${rows.length === 1 ? "" : "s"} · ${totalRated} rated`;
  }

  if (!rows.length) {
    if (tableWrap) tableWrap.hidden = true;
    if (emptyEl) {
      emptyEl.hidden = false;
      emptyEl.textContent =
        activeFilter === "rated"
          ? "Rate saved places or events to compute hit rates."
          : "No attributed sources in this view yet.";
    }
    tbody.replaceChildren();
    return;
  }

  if (tableWrap) tableWrap.hidden = false;
  if (emptyEl) emptyEl.hidden = true;

  // Respect user's active column sort if already set via wireSortableTable
  const sortState = _sourcesTableCtrl?.getState?.();
  if (sortState && sortState.direction !== "none" && sortState.key) {
    const key = sortState.key;
    const type = key === "source" ? "text" : "number";
    rows = sortRows(rows, {
      type,
      direction: sortState.direction,
      getValue: (r) => {
        if (key === "source") return r.source;
        if (key === "hit_rate") return r.hit_rate_pct;
        if (key === "great_count") return r.great_count * 1000 + r.good_count * 10 - r.bad_count;
        if (key === "rated_count") return r.rated_count;
        return r.hit_rate_pct;
      },
    });
  }

  tbody.replaceChildren();
  for (const row of rows) {
    const tr = document.createElement("tr");
    const openSource = () => {
      const preferred = activeFilter === "place" || activeFilter === "event" ? activeFilter : "";
      filterByRecommendedSource(row.source, { preferredMode: preferred });
    };
    tr.addEventListener("click", (e) => {
      const target = /** @type {Element | null} */ (e.target instanceof Element ? e.target : null);
      if (target?.closest("button, a")) return;
      openSource();
    });

    // Column 1: Source (<th scope="row">)
    const th = document.createElement("th");
    th.scope = "row";
    th.dataset.col = "source";
    th.dataset.sortValue = row.source;

    const srcBtn = document.createElement("button");
    srcBtn.type = "button";
    srcBtn.className = "source-name-btn";
    srcBtn.textContent = row.source;
    srcBtn.setAttribute("aria-label", `Filter saved items recommended by ${row.source}`);
    srcBtn.addEventListener("click", openSource);

    const srcWrap = document.createElement("div");
    srcWrap.className = "source-cell-stack";
    srcWrap.append(srcBtn);
    if (row.sample_hits.length) {
      const sub = document.createElement("span");
      sub.className = "muted tiny source-sample-hits";
      sub.textContent = row.sample_hits.join(", ");
      srcWrap.append(sub);
    }
    th.append(srcWrap);

    // Column 2: Hit Rate (Great + Good / Rated)
    const tdRate = document.createElement("td");
    tdRate.className = "num";
    tdRate.dataset.col = "hit_rate";
    tdRate.dataset.label = "Hit Rate";
    if (row.hit_rate_pct !== null) {
      tdRate.dataset.sortValue = String(row.hit_rate_pct);
      const pill = document.createElement("span");
      pill.className =
        row.hit_rate_pct >= 75
          ? "tb-delta tb-delta-pos"
          : row.hit_rate_pct >= 50
            ? "tb-delta tb-delta-flat"
            : "tb-delta tb-delta-neg";
      pill.textContent = `${row.hit_rate_pct}%`;
      tdRate.append(pill);
    } else {
      tdRate.dataset.sortValue = "";
      const dash = document.createElement("span");
      dash.className = "muted tiny";
      dash.textContent = "Unrated";
      tdRate.append(dash);
    }

    // Column 3: Outcomes breakdown + stacked micro-viz bar
    const tdOut = document.createElement("td");
    tdOut.dataset.col = "outcomes";
    tdOut.dataset.label = "Outcomes";
    tdOut.dataset.sortValue = String(row.great_count * 1000 + row.good_count * 10 - row.bad_count);
    const outWrap = document.createElement("div");
    outWrap.className = "source-outcomes-cell";
    const summary = document.createElement("span");
    summary.className = "source-outcomes-text num";
    summary.textContent = formatOutcomeSummary(row);
    outWrap.append(summary);
    if (row.rated_count > 0) {
      outWrap.append(_buildStackedBar(row));
    }
    tdOut.append(outWrap);

    // Column 4: Rated / Total
    const tdCount = document.createElement("td");
    tdCount.className = "num";
    tdCount.dataset.col = "rated";
    tdCount.dataset.label = "Rated";
    tdCount.dataset.sortValue = String(row.rated_count);
    tdCount.textContent = `${row.rated_count} / ${row.total_saved}`;

    tr.append(th, tdRate, tdOut, tdCount);
    tbody.append(tr);
  }
}

export function renderGazetteerSourceStrip() {
  const strip = $("nb-sources-strip");
  if (!strip) return;
  strip.replaceChildren();

  const rawRows = state.tasteSummary?.source_hit_rates || [];
  const rated = filterSourceHitRateRows(rawRows, "rated").filter((r) => r.places_count > 0);
  const top = rated.length ? rated.slice(0, 4) : filterSourceHitRateRows(rawRows, "place").slice(0, 4);

  if (!top.length || state.gazetteer.sheetOpen) {
    strip.hidden = true;
    return;
  }

  strip.hidden = false;
  const label = document.createElement("span");
  label.className = "discover-group-label nb-sources-label";
  label.textContent = "Sources";

  const chips = document.createElement("div");
  chips.className = "tb-chip-bar nb-sources-chips";
  for (const row of top) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    const sp = document.createElement("span");
    sp.textContent =
      row.hit_rate_pct !== null
        ? `${row.source} · ${row.hit_rate_pct}%`
        : `${row.source} (${row.places_count})`;
    btn.append(sp);
    btn.addEventListener("click", () => filterByRecommendedSource(row.source, { preferredMode: "place" }));
    chips.append(btn);
  }

  const allBtn = document.createElement("button");
  allBtn.type = "button";
  allBtn.className = "btn btn-ghost btn-sm nb-sources-all-btn";
  const allSp = document.createElement("span");
  allSp.textContent = "Full Index";
  allBtn.append(allSp);
  allBtn.addEventListener("click", () => {
    appHooks.setActiveTab("discover");
    const sec = $("discover-sources-index-section");
    if (sec && !sec.hidden) {
      requestAnimationFrame(() => scrollIntoViewSafe(sec, { block: "start" }));
    }
  });

  strip.append(label, chips, allBtn);
}

function _syncMobileSortSelect(key, direction) {
  const sel = $("discover-sources-sort-select");
  if (!sel) return;
  const candidate = `${key}:${direction}`;
  const hasOpt = Array.from(sel.options || []).some((o) => o.value === candidate);
  if (hasOpt) sel.value = candidate;
}

export function initSourceHitRateTable() {
  const table = $("discover-sources-table");
  if (table && !_sourcesTableCtrl) {
    _sourcesTableCtrl = wireSortableTable(table, {
      domSort: true,
      onSort: ({ key, direction }) => _syncMobileSortSelect(key, direction),
    });
  }

  $("discover-sources-sort-select")?.addEventListener("change", (e) => {
    const raw = String(e.target.value || "hit_rate:descending");
    const [key, dir] = raw.split(":");
    if (_sourcesTableCtrl?.sortBy && key && (dir === "ascending" || dir === "descending")) {
      _sourcesTableCtrl.sortBy(key, dir);
      const statusEl = $("discover-sources-sort-status");
      const tbody = $("discover-sources-tbody");
      const label = e.target.selectedOptions?.[0]?.textContent || key;
      if (statusEl) {
        statusEl.textContent = `${label}, ${tbody?.children?.length || 0} sources`;
      }
    }
  });

  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#discover-sources-filter-bar button")
  ).forEach((btn) => {
    btn.addEventListener("click", () => {
      state.sourceIndexFilter = btn.dataset.sourceFilter || "all";
      renderSourceHitRateIndex();
    });
  });
}
