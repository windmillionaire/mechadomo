/* Radar — Tab 2 (Saved -> Places): Neighborhood Gazetteer Index & Printable Pocket Outing Sheet (RADAR-3) */

import { printSection, tbIcon } from "toolbox-ui";
import { formatEventDateLabel, formatPlainDate, getEventDeadlineInfo, localTodayIso } from "../dates.js";
import { $, formatShortCost } from "../dom.js";
import { appHooks, state } from "../state.js";

function _normKey(val) {
  return String(val || "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

function _getSourcePlaces() {
  if (Array.isArray(state.gazetteerPlaces)) return state.gazetteerPlaces;
  if (state.placeFilters.status === "all") return state.places || [];
  // Offline/initial fallback: combine cached places with tasteSummary lists (deduped by id)
  const byId = new Map();
  for (const p of state.places || []) {
    if (p?.id) byId.set(p.id, p);
  }
  for (const p of [
    ...(state.tasteSummary?.want_places || []),
    ...(state.tasteSummary?.great_places || []),
    ...(state.tasteSummary?.good_places || []),
  ]) {
    if (p?.id && !byId.has(p.id)) byId.set(p.id, p);
  }
  return Array.from(byId.values());
}

/**
 * Filter active events overlaid on the Neighborhoods Gazetteer against active Place filters.
 * Hides unrelated events when place-only facets (category, tag, rating) are active and respects recommended_by.
 * Pure helper exported for unit testing.
 */
export function filterNeighborhoodEvents(events, placeFilters = {}) {
  const f = placeFilters || {};
  if (_normKey(f.category) || _normKey(f.tag) || _normKey(f.rating)) {
    return [];
  }
  const fCity = _normKey(f.city);
  const fArea = _normKey(f.area);
  const fNb = _normKey(f.neighborhood);
  const fRec = _normKey(f.recommended_by);
  const fQ = _normKey(f.q);

  return (events || []).filter((ev) => {
    if (!ev || ev.is_past) return false;
    if (ev.status !== "want" && ev.status !== "ticketed") return false;
    if (fCity && _normKey(ev.city) !== fCity) return false;
    if (fArea && _normKey(ev.area) !== fArea) return false;
    if (fNb && _normKey(ev.neighborhood) !== fNb) return false;
    if (fRec && _normKey(ev.recommended_by) !== fRec) return false;
    if (fQ) {
      const hay = _normKey(
        [ev.title, ev.category, ev.venue_name, ev.neighborhood, ev.area, ev.city, ev.recommended_by, ev.notes].join(" "),
      );
      if (!hay.includes(fQ)) return false;
    }
    return true;
  });
}

function _getSourceEvents() {
  const raw = state.activeEvents?.length ? state.activeEvents : state.events || [];
  return filterNeighborhoodEvents(raw, state.placeFilters);
}

function _placeRankForLedger(p) {
  if (p.status === "want") return 0;
  if (p.rating === "Great") return 1;
  if (p.status === "visited") return 2;
  return 3;
}

/**
 * Group non-passed places and active events into Area -> Neighborhood gazetteer buckets.
 * Pure helper exported for unit testing.
 */
export function groupNeighborhoods(places, events, { homeArea = "" } = {}) {
  const groupsMap = new Map();

  const ensureBucket = (city, area, neighborhood) => {
    const cleanCity = String(city || "").trim();
    const cleanArea = String(area || "").trim();
    const cleanNb = String(neighborhood || "").trim();
    const displayArea = cleanArea || cleanCity || "Other Areas";
    const displayNb = cleanNb || cleanArea || cleanCity || "General";
    const key = `${_normKey(displayArea)}|${_normKey(displayNb)}`;
    if (!groupsMap.has(key)) {
      groupsMap.set(key, {
        key,
        city: cleanCity,
        area: cleanArea,
        neighborhood: cleanNb,
        displayArea,
        displayNb,
        places: [],
        events: [],
      });
    }
    const bucket = groupsMap.get(key);
    if (!bucket.city && cleanCity) bucket.city = cleanCity;
    if (!bucket.area && cleanArea) bucket.area = cleanArea;
    if (!bucket.neighborhood && cleanNb) bucket.neighborhood = cleanNb;
    return bucket;
  };

  for (const p of places || []) {
    if (!p || p.status === "passed") continue;
    const b = ensureBucket(p.city, p.area, p.neighborhood);
    b.places.push(p);
  }
  for (const ev of events || []) {
    if (!ev || ev.is_past || (ev.status !== "want" && ev.status !== "ticketed")) continue;
    const b = ensureBucket(ev.city, ev.area, ev.neighborhood);
    b.events.push(ev);
  }

  const areasMap = new Map();
  for (const b of groupsMap.values()) {
    b.places.sort((a, z) => {
      const rankDiff = _placeRankForLedger(a) - _placeRankForLedger(z);
      if (rankDiff !== 0) return rankDiff;
      return String(a.name || "").localeCompare(String(z.name || ""));
    });
    b.events.sort((a, z) => String(a.start_date || "9999-12-31").localeCompare(String(z.start_date || "9999-12-31")));
    b.wantCount = b.places.filter((p) => p.status === "want").length;
    b.greatCount = b.places.filter((p) => p.rating === "Great").length;
    b.eventCount = b.events.length;

    const areaKey = _normKey(b.displayArea);
    if (!areasMap.has(areaKey)) {
      areasMap.set(areaKey, { area: b.displayArea, neighborhoods: [] });
    }
    areasMap.get(areaKey).neighborhoods.push(b);
  }

  const homeAreaNorm = _normKey(homeArea);
  const areaList = Array.from(areasMap.values()).sort((a, b) => {
    const aHome = homeAreaNorm && _normKey(a.area) === homeAreaNorm ? 0 : 1;
    const bHome = homeAreaNorm && _normKey(b.area) === homeAreaNorm ? 0 : 1;
    if (aHome !== bHome) return aHome - bHome;
    if (a.area === "Other Areas") return 1;
    if (b.area === "Other Areas") return -1;
    return a.area.localeCompare(b.area);
  });

  for (const group of areaList) {
    group.neighborhoods.sort((a, b) => {
      const scoreA = a.wantCount * 2 + a.greatCount + a.eventCount * 2;
      const scoreB = b.wantCount * 2 + b.greatCount + b.eventCount * 2;
      if (scoreA !== scoreB) return scoreB - scoreA;
      return a.displayNb.localeCompare(b.displayNb);
    });
  }

  return areaList;
}

/**
 * Filter a neighborhood's entries for the Pocket Outing Sheet and balance across
 * two foldable print columns (.tb-print-cols-2-fold).
 * Pure helper exported for unit testing.
 */
export function balancePocketColumns(selectedBuckets, { includeFavorites = true, includeEvents = true } = {}) {
  const blocks = (selectedBuckets || []).map((nb) => {
    const spots = (nb.places || []).filter(
      (p) =>
        p.business_status !== "permanently_closed" &&
        (p.status === "want" || (includeFavorites && p.rating === "Great")),
    );
    const evs = includeEvents ? nb.events || [] : [];
    const entries = [
      ...spots.map((p) => ({ kind: "place", item: p })),
      ...evs.map((ev) => ({ kind: "event", item: ev })),
    ];
    return {
      key: nb.key,
      title: nb.displayArea && nb.displayArea !== nb.displayNb ? `${nb.displayNb} (${nb.displayArea})` : nb.displayNb,
      entries,
      spotCount: spots.length,
      eventCount: evs.length,
    };
  });

  /** @type {{ left: any[], right: any[], totalSpots: number, totalEvents: number }} */
  const result = {
    left: [],
    right: [],
    totalSpots: blocks.reduce((acc, b) => acc + b.spotCount, 0),
    totalEvents: blocks.reduce((acc, b) => acc + b.eventCount, 0),
  };

  if (blocks.length === 1) {
    const only = blocks[0];
    if (only.entries.length <= 2) {
      result.left.push(only);
    } else {
      const splitAt = Math.ceil(only.entries.length / 2);
      result.left.push({ ...only, entries: only.entries.slice(0, splitAt) });
      result.right.push({
        ...only,
        title: `${only.title} (cont.)`,
        entries: only.entries.slice(splitAt),
      });
    }
    return result;
  }

  let leftWeight = 0;
  let rightWeight = 0;
  for (const block of blocks) {
    const weight = Math.max(1, block.entries.length + 1);
    if (leftWeight <= rightWeight) {
      result.left.push(block);
      leftWeight += weight;
    } else {
      result.right.push(block);
      rightWeight += weight;
    }
  }
  return result;
}

function _buildPaperBlockEl(block) {
  const sec = document.createElement("section");
  sec.className = "paper-nb-block tb-print-keep";

  const h = document.createElement("h3");
  h.className = "paper-nb-title";
  h.textContent = block.title;
  sec.append(h);

  if (!block.entries.length) {
    const empty = document.createElement("div");
    empty.className = "paper-entry paper-addr";
    empty.textContent = "No spots selected under current sheet options.";
    sec.append(empty);
    return sec;
  }

  for (const entry of block.entries) {
    const row = document.createElement("div");
    row.className = "paper-entry tb-print-keep";

    const head = document.createElement("div");
    head.className = "paper-entry-head";

    const strong = document.createElement("strong");
    const tag = document.createElement("span");

    if (entry.kind === "place") {
      const p = entry.item;
      strong.textContent = p.name;
      const isGreat = p.rating === "Great";
      tag.className = `paper-tag${isGreat ? " is-great" : ""}`;
      tag.textContent = [isGreat ? "Great" : "Want", p.price_level].filter(Boolean).join(" · ");
      head.append(strong, tag);

      const addr = document.createElement("div");
      addr.className = "paper-addr";
      addr.textContent = [p.address, p.category, p.recommended_by ? `Via ${p.recommended_by}` : ""]
        .filter(Boolean)
        .join(" · ");
      row.append(head, addr);

      const noteText = p.notes || p.description;
      if (noteText) {
        const note = document.createElement("div");
        note.className = "paper-note";
        note.textContent = noteText.length > 160 ? `${noteText.slice(0, 158)}...` : noteText;
        row.append(note);
      }
    } else {
      const ev = entry.item;
      const dl = getEventDeadlineInfo(ev);
      const cost = formatShortCost(ev.cost_note);
      strong.textContent = ev.title;
      tag.className = "paper-tag is-event";
      tag.textContent = [ev.status === "ticketed" ? "Going" : "Event", cost].filter(Boolean).join(" · ");
      head.append(strong, tag);

      const schedParts = [formatEventDateLabel(ev)];
      if (dl?.urgent) schedParts.push(dl.label);
      else if (ev.closing_soon) schedParts.push(ev.days_until_end === 0 ? "Ends today" : `Closes in ${ev.days_until_end}d`);
      if (ev.venue_name) schedParts.push(ev.venue_name);

      const addr = document.createElement("div");
      addr.className = "paper-addr";
      addr.textContent = schedParts.filter(Boolean).join(" · ");
      row.append(head, addr);

      const noteText = ev.notes || ev.description;
      if (noteText) {
        const note = document.createElement("div");
        note.className = "paper-note";
        note.textContent = noteText.length > 140 ? `${noteText.slice(0, 138)}...` : noteText;
        row.append(note);
      }
    }

    sec.append(row);
  }

  return sec;
}

function _formatTitleList(names) {
  if (!names.length) return "Pocket Outing Sheet";
  if (names.length === 1) return names[0];
  if (names.length === 2) return `${names[0]} & ${names[1]}`;
  return `${names.slice(0, -1).join(", ")} & ${names[names.length - 1]}`;
}

function _renderPocketSheet(allBuckets) {
  const selectedSet = new Set(state.gazetteer.selectedKeys);
  const picked = allBuckets.filter((b) => selectedSet.has(b.key));
  const titleEl = $("radar-pocket-title");
  const metaEl = $("radar-pocket-meta");
  const colsEl = $("radar-pocket-columns");
  if (!titleEl || !metaEl || !colsEl) return;

  const balanced = balancePocketColumns(picked, {
    includeFavorites: state.gazetteer.includeFavorites,
    includeEvents: state.gazetteer.includeEvents,
  });

  const sheetTitle = _formatTitleList(picked.map((b) => b.displayNb));
  titleEl.textContent = sheetTitle;

  const todayLabel = formatPlainDate(localTodayIso(), { includeYear: true });
  const parts = [
    "Radar Pocket Sheet",
    `${balanced.totalSpots} spot${balanced.totalSpots === 1 ? "" : "s"}`,
  ];
  if (state.gazetteer.includeEvents && balanced.totalEvents > 0) {
    parts.push(`${balanced.totalEvents} active event${balanced.totalEvents === 1 ? "" : "s"}`);
  }
  if (todayLabel) parts.push(todayLabel);
  metaEl.textContent = parts.join(" · ");

  colsEl.replaceChildren();
  const leftCol = document.createElement("div");
  leftCol.className = "paper-col";
  for (const blk of balanced.left) leftCol.append(_buildPaperBlockEl(blk));

  const rightCol = document.createElement("div");
  rightCol.className = "paper-col";
  for (const blk of balanced.right) rightCol.append(_buildPaperBlockEl(blk));

  colsEl.append(leftCol, rightCol);
}

function _drillDownNeighborhood(nb, targetView) {
  state.placeFilters.city = nb.city || "";
  state.placeFilters.area = nb.area || "";
  state.placeFilters.neighborhood = nb.neighborhood || "";
  if (state.placeFilters.status === "passed") {
    state.placeFilters.status = "all";
    document.querySelectorAll("#places-status-toggle button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-place-status") === "all"));
    });
  }
  state.gazetteer.sheetOpen = false;
  appHooks.renderFacetSelects();
  appHooks.setPlacesView(targetView);
  void appHooks.loadPlaces();
}

export function renderNeighborhoodsView() {
  const indexPane = $("neighborhoods-index-pane");
  const pocketPane = $("neighborhoods-pocket-pane");
  if (!indexPane || !pocketPane) return;

  const areaGroups = groupNeighborhoods(_getSourcePlaces(), _getSourceEvents(), {
    homeArea: state.preferences?.home_area || "",
  });
  const allBuckets = areaGroups.flatMap((g) => g.neighborhoods);
  const validKeys = new Set(allBuckets.map((b) => b.key));
  state.gazetteer.selectedKeys = state.gazetteer.selectedKeys.filter((k) => validKeys.has(k));

  const selectedSet = new Set(state.gazetteer.selectedKeys);
  if (!selectedSet.size && state.gazetteer.sheetOpen) {
    state.gazetteer.sheetOpen = false;
  }

  const sheetBar = $("nb-sheet-bar");
  const nbWrap = $("places-neighborhoods-wrap");
  const savedPlacesView = $("saved-places-view");
  const summaryEl = $("nb-selected-summary");
  const hintEl = $("nb-selected-hint");
  const openBtn = $("nb-open-sheet-btn");
  const openLbl = $("nb-open-sheet-label");
  const clearBtn = $("nb-clear-selection-btn");

  const pickedCount = selectedSet.size;
  if (summaryEl) {
    summaryEl.textContent = pickedCount
      ? `${pickedCount} neighborhood${pickedCount === 1 ? "" : "s"} selected`
      : "Select 1–3 neighborhoods";
  }
  if (hintEl) {
    hintEl.textContent = "for Pocket Outing Sheet";
  }
  if (openBtn) openBtn.disabled = pickedCount === 0;
  if (openLbl) openLbl.textContent = state.gazetteer.sheetOpen ? "Back to Index" : "Preview Sheet";
  if (clearBtn) clearBtn.hidden = pickedCount === 0 || state.gazetteer.sheetOpen;
  if (sheetBar) sheetBar.hidden = pickedCount === 0 || state.gazetteer.sheetOpen;
  if (nbWrap) nbWrap.classList.toggle("has-nb-selection", pickedCount > 0 && !state.gazetteer.sheetOpen);
  if (savedPlacesView) savedPlacesView.classList.toggle("is-pocket-sheet-open", Boolean(state.gazetteer.sheetOpen));

  const favOpt = $("nb-opt-favorites");
  if (favOpt?.parentElement) favOpt.parentElement.classList.toggle("is-checked", Boolean(state.gazetteer.includeFavorites));
  const evOpt = $("nb-opt-events");
  if (evOpt?.parentElement) evOpt.parentElement.classList.toggle("is-checked", Boolean(state.gazetteer.includeEvents));

  indexPane.hidden = state.gazetteer.sheetOpen;
  pocketPane.hidden = !state.gazetteer.sheetOpen;

  indexPane.replaceChildren();
  if (!areaGroups.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "No saved neighborhoods match the current filters.";
    indexPane.append(empty);
    return;
  }

  for (const group of areaGroups) {
    const divider = document.createElement("div");
    divider.className = "area-divider";
    const tab = document.createElement("span");
    tab.className = "area-tab-label";
    tab.textContent = group.area;
    const rule = document.createElement("span");
    rule.className = "area-rule";
    rule.setAttribute("aria-hidden", "true");
    divider.append(tab, rule);
    indexPane.append(divider);

    const grid = document.createElement("div");
    grid.className = "gazetteer-grid";

    for (const nb of group.neighborhoods) {
      const isPicked = selectedSet.has(nb.key);
      const card = document.createElement("article");
      card.className = `nb-card${isPicked ? " is-picked" : ""}`;

      const head = document.createElement("div");
      head.className = "nb-card-head";
      const h = document.createElement("h3");
      h.className = "nb-title";
      h.textContent = nb.displayNb;

      const pickLbl = document.createElement("label");
      pickLbl.className = `nb-pick-label${isPicked ? " is-picked" : ""}`;
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = isPicked;
      cb.setAttribute("autocomplete", "off");
      cb.setAttribute("data-1p-ignore", "true");
      cb.setAttribute("data-lpignore", "true");
      cb.setAttribute("data-bwignore", "true");
      cb.setAttribute("data-form-type", "other");
      cb.setAttribute("aria-label", `Select ${nb.displayNb} for Pocket Outing Sheet`);
      cb.addEventListener("change", () => {
        const next = new Set(state.gazetteer.selectedKeys);
        if (cb.checked) next.add(nb.key);
        else next.delete(nb.key);
        state.gazetteer.selectedKeys = Array.from(next);
        renderNeighborhoodsView();
      });
      const checkIcon = tbIcon("check", "sm");
      checkIcon.classList.add("nb-pick-check-icon");
      const cbSpan = document.createElement("span");
      cbSpan.textContent = isPicked ? "On Sheet" : "Sheet";
      pickLbl.append(cb, checkIcon, cbSpan);
      head.append(h, pickLbl);

      const counts = document.createElement("div");
      counts.className = "nb-counts";
      if (nb.wantCount) {
        const b = document.createElement("span");
        b.className = "badge pill-accent num";
        b.textContent = `${nb.wantCount} Want`;
        counts.append(b);
      }
      if (nb.greatCount) {
        const b = document.createElement("span");
        b.className = "badge pill-ok num";
        b.textContent = `${nb.greatCount} Great`;
        counts.append(b);
      }
      if (nb.eventCount) {
        const b = document.createElement("span");
        b.className = "badge pill-warn num";
        b.textContent = `${nb.eventCount} Event${nb.eventCount === 1 ? "" : "s"}`;
        counts.append(b);
      }
      if (!counts.childElementCount) {
        const b = document.createElement("span");
        b.className = "badge badge-quiet num";
        b.textContent = `${nb.places.length} Visited`;
        counts.append(b);
      }

      const ledger = document.createElement("div");
      ledger.className = "nb-ledger";
      const sampleSpots = nb.places.slice(0, 3);
      for (const p of sampleSpots) {
        const row = document.createElement("div");
        row.className = "nb-ledger-row";
        const left = document.createElement("span");
        left.className = "nb-ledger-name";
        const dot = document.createElement("span");
        dot.className =
          p.rating === "Great" ? "nb-dot nb-dot-great" : p.status === "visited" ? "nb-dot nb-dot-visited" : "nb-dot nb-dot-want";
        dot.setAttribute("aria-hidden", "true");
        const nm = document.createElement("span");
        nm.className = "nb-ledger-title";
        nm.textContent = p.name;
        left.append(dot, nm);

        const right = document.createElement("span");
        right.className = "nb-ledger-sub";
        const shortCat = String(p.category || "").split(" ")[0];
        right.textContent = [p.price_level, p.recommended_by ? `Via ${p.recommended_by}` : shortCat]
          .filter(Boolean)
          .join(" · ");
        row.append(left, right);
        ledger.append(row);
      }
      if (!sampleSpots.length && nb.events.length) {
        for (const ev of nb.events.slice(0, 2)) {
          const row = document.createElement("div");
          row.className = "nb-ledger-row";
          const left = document.createElement("span");
          left.className = "nb-ledger-name";
          const dot = document.createElement("span");
          dot.className = "nb-dot nb-dot-event";
          dot.setAttribute("aria-hidden", "true");
          const nm = document.createElement("span");
          nm.className = "nb-ledger-title";
          nm.textContent = ev.title;
          left.append(dot, nm);
          const right = document.createElement("span");
          right.className = "nb-ledger-sub";
          right.textContent = formatShortCost(ev.cost_note) || "Event";
          row.append(left, right);
          ledger.append(row);
        }
      }

      const foot = document.createElement("div");
      foot.className = "nb-card-foot";
      const totalMeta = document.createElement("span");
      totalMeta.className = "nb-ledger-sub num";
      const countParts = [`${nb.places.length} spot${nb.places.length === 1 ? "" : "s"}`];
      if (nb.eventCount) countParts.push(`${nb.eventCount} event${nb.eventCount === 1 ? "" : "s"}`);
      totalMeta.textContent = countParts.join(" · ");

      const footActions = document.createElement("div");
      footActions.className = "nb-card-actions";

      const listBtn = document.createElement("button");
      listBtn.type = "button";
      listBtn.className = "btn btn-ghost btn-sm";
      const lSp = document.createElement("span");
      lSp.textContent = "List";
      listBtn.append(lSp);
      listBtn.addEventListener("click", () => _drillDownNeighborhood(nb, "list"));

      const mapBtn = document.createElement("button");
      mapBtn.type = "button";
      mapBtn.className = "btn btn-ghost btn-sm";
      const mSp = document.createElement("span");
      mSp.textContent = "Map";
      mapBtn.append(mSp);
      mapBtn.addEventListener("click", () => _drillDownNeighborhood(nb, "map"));

      const soloBtn = document.createElement("button");
      soloBtn.type = "button";
      soloBtn.className = "btn btn-secondary btn-sm nb-solo-sheet-btn";
      const sSp = document.createElement("span");
      sSp.textContent = "Sheet";
      soloBtn.append(sSp);
      soloBtn.addEventListener("click", () => {
        state.gazetteer.selectedKeys = [nb.key];
        state.gazetteer.sheetOpen = true;
        renderNeighborhoodsView();
      });

      footActions.append(listBtn, mapBtn, soloBtn);
      foot.append(totalMeta, footActions);

      card.append(head, counts, ledger, foot);
      grid.append(card);
    }

    indexPane.append(grid);
  }

  if (state.gazetteer.sheetOpen) {
    _renderPocketSheet(allBuckets);
  }
}

export function wireNeighborhoodsViewEvents() {
  $("nb-open-sheet-btn")?.addEventListener("click", () => {
    if (!state.gazetteer.selectedKeys.length) return;
    state.gazetteer.sheetOpen = !state.gazetteer.sheetOpen;
    renderNeighborhoodsView();
  });

  $("nb-clear-selection-btn")?.addEventListener("click", () => {
    state.gazetteer.selectedKeys = [];
    state.gazetteer.sheetOpen = false;
    renderNeighborhoodsView();
  });

  $("nb-back-to-index-btn")?.addEventListener("click", () => {
    state.gazetteer.sheetOpen = false;
    renderNeighborhoodsView();
  });

  $("nb-opt-favorites")?.addEventListener("change", (e) => {
    state.gazetteer.includeFavorites = Boolean(e.target.checked);
    renderNeighborhoodsView();
  });

  $("nb-opt-events")?.addEventListener("change", (e) => {
    state.gazetteer.includeEvents = Boolean(e.target.checked);
    renderNeighborhoodsView();
  });

  $("nb-print-sheet-btn")?.addEventListener("click", () => {
    const title = $("radar-pocket-title")?.textContent || "Radar Pocket Outing Sheet";
    printSection("#radar-pocket-sheet", { title: `${title} — Radar` });
  });
}
