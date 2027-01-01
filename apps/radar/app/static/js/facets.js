/* Radar — Saved Places & Events Facet Dropdowns, Filter Drawers & Tag Chips */

import { swapPanel, tbIcon } from "toolbox-ui";
import { $, createRatingBtn, populateSelect, setCountBadge } from "./dom.js";
import {
  EVENT_CATEGORIES,
  PLACE_CATEGORIES,
  RATING_TIERS,
  appHooks,
  state,
} from "./state.js";

function _renderActiveSourceBar(containerId, sourceLabel, onClear) {
  const bar = $(containerId);
  if (!bar) return;
  bar.replaceChildren();
  const clean = String(sourceLabel || "").trim();
  if (!clean) {
    bar.hidden = true;
    return;
  }
  bar.hidden = false;
  const chip = document.createElement("span");
  chip.className = "active-source-chip";
  const lbl = document.createElement("span");
  lbl.textContent = `Via: ${clean}`;
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn-chip-close";
  closeBtn.setAttribute("aria-label", `Clear source filter ${clean}`);
  closeBtn.append(tbIcon("close", "sm"));
  closeBtn.addEventListener("click", onClear);
  chip.append(lbl, closeBtn);
  bar.append(chip);
}

export function renderFacetSelects() {
  const f = state.facets || {};
  const cities = f.cities || [];
  const pCity = state.placeFilters.city;
  const pAreas = pCity ? f.areas_by_city?.[pCity] || [] : Object.values(f.areas_by_city || {}).flat();
  const uniquePAreas = [...new Set(pAreas)].sort((a, b) => a.localeCompare(b));
  populateSelect($("places-city-select"), cities, "All cities", pCity);
  populateSelect($("places-area-select"), uniquePAreas, "All areas", state.placeFilters.area);

  const scopeKey = `${(pCity || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim()}|${(state.placeFilters.area || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim()}`;
  let nbs = f.neighborhoods_by_scope?.[scopeKey] || [];
  if (!pCity) {
    nbs = [...new Set(Object.values(f.neighborhoods_by_scope || {}).flat())].sort((a, b) => a.localeCompare(b));
  }
  populateSelect($("places-neighborhood-select"), nbs, "All neighborhoods", state.placeFilters.neighborhood);
  populateSelect($("places-category-select"), PLACE_CATEGORIES, "All categories", state.placeFilters.category);

  const eCity = state.eventFilters.city;
  const eAreas = eCity ? f.areas_by_city?.[eCity] || [] : uniquePAreas;
  populateSelect($("events-city-select"), cities, "All cities", eCity);
  populateSelect($("events-area-select"), [...new Set(eAreas)], "All areas", state.eventFilters.area);
  const eScopeKey = `${(eCity || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim()}|${(state.eventFilters.area || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim()}`;
  let eNbs = f.neighborhoods_by_scope?.[eScopeKey] || [];
  if (!eCity) {
    eNbs = [...new Set(Object.values(f.neighborhoods_by_scope || {}).flat())].sort((a, b) => a.localeCompare(b));
  }
  populateSelect($("events-neighborhood-select"), eNbs, "All neighborhoods", state.eventFilters.neighborhood);
  populateSelect($("events-category-select"), EVENT_CATEGORIES, "All categories", state.eventFilters.category);

  // Event rating pills inside collapsible Filters drawer (POLISH-RADAR-2)
  const eRatingWrap = $("events-rating-pills");
  if (eRatingWrap) {
    eRatingWrap.replaceChildren();
    for (const tier of RATING_TIERS) {
      const btn = createRatingBtn(tier, {
        className: "shelf-rating-chip",
        pressed: state.eventFilters.rating === tier.value,
      });
      btn.addEventListener("click", () => {
        state.eventFilters.rating = state.eventFilters.rating === tier.value ? "" : tier.value;
        renderFacetSelects();
        appHooks.loadEvents();
      });
      eRatingWrap.append(btn);
    }
  }

  // Event tag filter chips (POLISH-RADAR-2)
  const evChipsWrap = $("events-tag-chips");
  if (evChipsWrap) {
    const evTags = (f.event_tags || []).slice(0, 18);
    evChipsWrap.replaceChildren();
    if (evTags.length) {
      evChipsWrap.hidden = false;
      for (const t of evTags) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "tb-chip";
        btn.setAttribute("aria-pressed", String(state.eventFilters.tag === t));
        const span = document.createElement("span");
        span.textContent = t;
        btn.append(span);
        btn.addEventListener("click", () => {
          state.eventFilters.tag = state.eventFilters.tag === t ? "" : t;
          renderFacetSelects();
          appHooks.loadEvents();
        });
        evChipsWrap.append(btn);
      }
    } else {
      evChipsWrap.hidden = true;
    }
  }

  // Place rating pills inside collapsible Filters drawer (always available in Neighborhoods)
  const pRatingWrap = $("places-rating-pills");
  if (pRatingWrap) {
    const showRating =
      state.placesView === "neighborhoods" ||
      state.placeFilters.status === "visited" ||
      state.placeFilters.status === "all";
    if (!showRating && state.placeFilters.rating) state.placeFilters.rating = "";
    pRatingWrap.hidden = !showRating;
    pRatingWrap.replaceChildren();
    if (showRating) {
      for (const tier of RATING_TIERS) {
        const btn = createRatingBtn(tier, {
          className: "shelf-rating-chip",
          pressed: state.placeFilters.rating === tier.value,
        });
        btn.addEventListener("click", () => {
          state.placeFilters.rating = state.placeFilters.rating === tier.value ? "" : tier.value;
          renderFacetSelects();
          appHooks.loadPlaces();
        });
        pRatingWrap.append(btn);
      }
    }
  }

  // Place tag filter chips
  const chipsWrap = $("places-tag-chips");
  const tags = (f.place_tags || []).slice(0, 18);
  chipsWrap.replaceChildren();
  if (tags.length) {
    chipsWrap.hidden = false;
    for (const t of tags) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "tb-chip";
      btn.setAttribute("aria-pressed", String(state.placeFilters.tag === t));
      const span = document.createElement("span");
      span.textContent = t;
      btn.append(span);
      btn.addEventListener("click", () => {
        state.placeFilters.tag = state.placeFilters.tag === t ? "" : t;
        renderFacetSelects();
        appHooks.loadPlaces();
      });
      chipsWrap.append(btn);
    }
  } else {
    chipsWrap.hidden = true;
  }

  const pActiveCount = [
    state.placeFilters.city,
    state.placeFilters.area,
    state.placeFilters.neighborhood,
    state.placeFilters.category,
    state.placeFilters.rating,
    state.placeFilters.tag,
    state.placeFilters.recommended_by,
  ].filter(Boolean).length;
  const pToggleBtn = $("places-filters-toggle-btn");
  const pBadge = $("places-filters-badge");
  const pFooter = $("places-filters-footer");
  const mapFilterBtn = $("map-mobile-filters-btn");
  const mapFilterCount = $("map-mobile-filters-count");
  if (pToggleBtn) pToggleBtn.classList.toggle("has-filters", pActiveCount > 0);
  if (pBadge) {
    setCountBadge(pBadge, pActiveCount);
    pBadge.hidden = pActiveCount === 0;
  }
  if (mapFilterBtn) mapFilterBtn.setAttribute("aria-pressed", String(pActiveCount > 0));
  if (mapFilterCount) {
    setCountBadge(mapFilterCount, pActiveCount);
    mapFilterCount.hidden = pActiveCount === 0;
  }
  if (pFooter) pFooter.hidden = pActiveCount === 0 && !state.placeFilters.q.trim();

  _renderActiveSourceBar("places-active-source-bar", state.placeFilters.recommended_by, () => {
    state.placeFilters.recommended_by = "";
    renderFacetSelects();
    appHooks.loadPlaces();
  });

  const eActiveCount = [
    state.eventFilters.month,
    state.eventFilters.city,
    state.eventFilters.area,
    state.eventFilters.neighborhood,
    state.eventFilters.category,
    state.eventFilters.status && state.eventFilters.status !== "all" ? state.eventFilters.status : "",
    state.eventFilters.rating,
    state.eventFilters.tag,
    state.eventFilters.recommended_by,
  ].filter(Boolean).length;
  const eToggleBtn = $("events-filters-toggle-btn");
  const eBadge = $("events-filters-badge");
  const eFooter = $("events-filters-footer");
  if (eToggleBtn) eToggleBtn.classList.toggle("has-filters", eActiveCount > 0);
  if (eBadge) {
    setCountBadge(eBadge, eActiveCount);
    eBadge.hidden = eActiveCount === 0;
  }
  if (eFooter) eFooter.hidden = eActiveCount === 0 && !state.eventFilters.q.trim();

  _renderActiveSourceBar("events-active-source-bar", state.eventFilters.recommended_by, () => {
    state.eventFilters.recommended_by = "";
    renderFacetSelects();
    appHooks.loadEvents();
  });
}

export function wireFacetEvents() {
  // Saved Places filters
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#places-status-toggle button")).forEach((btn) => {
    btn.addEventListener("click", () => {
      state.placeFilters.status = btn.dataset.placeStatus;
      document.querySelectorAll("#places-status-toggle button").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
      renderFacetSelects();
      appHooks.loadPlaces();
    });
  });

  $("places-filters-toggle-btn").addEventListener("click", () => {
    const drawer = $("places-filters-drawer");
    const open = drawer.hidden;
    swapPanel(
      drawer.parentElement,
      () => {
        drawer.hidden = !open;
      },
      { revealSelector: "#places-filters-drawer" },
    );
    $("places-filters-toggle-btn").setAttribute("aria-expanded", String(open));
    $("map-mobile-filters-btn")?.setAttribute("aria-expanded", String(open));
  });

  let placeSearchTimer = null;
  $("places-search-input").addEventListener("input", (e) => {
    state.placeFilters.q = e.target.value;
    clearTimeout(placeSearchTimer);
    placeSearchTimer = window.setTimeout(() => {
      renderFacetSelects();
      appHooks.loadPlaces();
    }, 180);
  });
  $("places-city-select").addEventListener("change", (e) => {
    state.placeFilters.city = e.target.value;
    state.placeFilters.area = "";
    state.placeFilters.neighborhood = "";
    renderFacetSelects();
    appHooks.loadPlaces();
  });
  $("places-area-select").addEventListener("change", (e) => {
    state.placeFilters.area = e.target.value;
    state.placeFilters.neighborhood = "";
    renderFacetSelects();
    appHooks.loadPlaces();
  });
  $("places-neighborhood-select").addEventListener("change", (e) => {
    state.placeFilters.neighborhood = e.target.value;
    renderFacetSelects();
    appHooks.loadPlaces();
  });
  $("places-category-select").addEventListener("change", (e) => {
    state.placeFilters.category = e.target.value;
    renderFacetSelects();
    appHooks.loadPlaces();
  });
  $("places-clear-filters-btn").addEventListener("click", () => {
    state.placeFilters = {
      status: state.placeFilters.status,
      city: "",
      area: "",
      neighborhood: "",
      category: "",
      rating: "",
      tag: "",
      recommended_by: "",
      q: "",
    };
    $("places-search-input").value = "";
    renderFacetSelects();
    appHooks.loadPlaces();
  });

  // Saved Events filters
  $("events-filters-toggle-btn").addEventListener("click", () => {
    const drawer = $("events-filters-drawer");
    const open = drawer.hidden;
    swapPanel(
      drawer.parentElement,
      () => {
        drawer.hidden = !open;
      },
      { revealSelector: "#events-filters-drawer" },
    );
    $("events-filters-toggle-btn").setAttribute("aria-expanded", String(open));
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#events-window-chips button")).forEach((btn) => {
    btn.addEventListener("click", () => {
      state.eventFilters.window = btn.dataset.eventWindow;
      state.eventFilters.month = "";
      $("events-month-input").value = "";
      document.querySelectorAll("#events-window-chips button").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
      renderFacetSelects();
      appHooks.loadEvents();
    });
  });

  let evSearchTimer = null;
  $("events-search-input").addEventListener("input", (e) => {
    state.eventFilters.q = e.target.value;
    clearTimeout(evSearchTimer);
    evSearchTimer = window.setTimeout(() => {
      renderFacetSelects();
      appHooks.loadEvents();
    }, 180);
  });
  $("events-month-input").addEventListener("change", (e) => {
    state.eventFilters.month = e.target.value;
    renderFacetSelects();
    appHooks.loadEvents();
  });
  $("events-city-select").addEventListener("change", (e) => {
    state.eventFilters.city = e.target.value;
    state.eventFilters.area = "";
    state.eventFilters.neighborhood = "";
    renderFacetSelects();
    appHooks.loadEvents();
  });
  $("events-area-select").addEventListener("change", (e) => {
    state.eventFilters.area = e.target.value;
    state.eventFilters.neighborhood = "";
    renderFacetSelects();
    appHooks.loadEvents();
  });
  $("events-neighborhood-select")?.addEventListener("change", (e) => {
    state.eventFilters.neighborhood = e.target.value;
    renderFacetSelects();
    appHooks.loadEvents();
  });
  $("events-category-select").addEventListener("change", (e) => {
    state.eventFilters.category = e.target.value;
    renderFacetSelects();
    appHooks.loadEvents();
  });
  $("events-status-select").addEventListener("change", (e) => {
    state.eventFilters.status = e.target.value;
    renderFacetSelects();
    appHooks.loadEvents();
  });
  $("events-clear-filters-btn").addEventListener("click", () => {
    state.eventFilters = {
      window: "active",
      month: "",
      city: "",
      area: "",
      neighborhood: "",
      category: "",
      status: "all",
      rating: "",
      tag: "",
      recommended_by: "",
      q: "",
    };
    $("events-search-input").value = "";
    $("events-month-input").value = "";
    $("events-status-select").value = "all";
    /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#events-window-chips button")).forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.eventWindow === "active"));
    });
    renderFacetSelects();
    appHooks.loadEvents();
  });
}
