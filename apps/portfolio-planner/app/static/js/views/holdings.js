/* Holdings & Accounts views: filter/sort toolbar, By-Account cards, and Cross-Account Consolidated table. */

import { preserveViewportState, sortRows, wireSortableTable } from "toolbox-ui";
import { fmtPct, fmtUsd } from "../../charts.js";
import { api } from "../api.js";
import {
  $,
  confirmAction,
  el,
  makeDafPillContent,
  makeRobotIcon,
  makeUiIcon,
  showToast,
  taxBucketLabel,
  taxBucketPillClass,
} from "../dom.js";
import {
  openAccountDialog,
  openClassifyDialog,
  openHoldingDialog,
  openSnapshotsDialog,
} from "../modals/holdings_modals.js";
import { HOLDINGS_VIEW_STORAGE_KEY, actions, state } from "../state.js";

/** @type {{ destroy: () => void } | null} */
let _consolidatedSortCtrl = null;

function clearConsolidatedSortController() {
  _consolidatedSortCtrl?.destroy?.();
  _consolidatedSortCtrl = null;
}

const CONSOLIDATED_SORT_COLUMNS = {
  ticker: { type: "text", getValue: (r) => (r.ticker !== "—" ? r.ticker : r.name) },
  shares: { type: "number", getValue: (r) => r.shares },
  value: { type: "number", getValue: (r) => r.effective_value_usd },
  basis: { type: "number", getValue: (r) => r.cost_basis_usd },
  gain: { type: "number", getValue: (r) => r.unrealized_gain_usd },
};

function resolveConsolidatedSortState() {
  const custom = state.holdingsFilter.consolidatedSort;
  if (custom && CONSOLIDATED_SORT_COLUMNS[custom.key]) {
    return {
      key: custom.key,
      direction: custom.direction === "ascending" ? "ascending" : "descending",
    };
  }
  const map = {
    value_desc: { key: "value", direction: "descending" },
    value_asc: { key: "value", direction: "ascending" },
    gain_desc: { key: "gain", direction: "descending" },
    gain_asc: { key: "gain", direction: "ascending" },
    ticker_asc: { key: "ticker", direction: "ascending" },
  };
  return map[state.holdingsFilter.sort] || { key: "value", direction: "descending" };
}

function makeConsolidatedSortHeader(
  label,
  { key, type = "text", numeric = false, defaultDir = "ascending", activeSort, tableId },
) {
  const thAttrs = {
    scope: "col",
    className: numeric ? "num" : "",
    dataset: { sortKey: key, sortType: type, sortDefault: defaultDir },
  };
  if (activeSort?.key === key) {
    thAttrs["aria-sort"] = activeSort.direction;
  }
  return el(
    "th",
    thAttrs,
    el(
      "button",
      {
        type: "button",
        className: "tb-sort-btn",
        commandfor: tableId,
        command: "--sort",
        "aria-description": "Sortable",
        dataset: { sortKey: key, sortDefault: defaultDir },
      },
      el("span", { textContent: label }),
    ),
  );
}

export function wireHoldingsFilters() {
  // Restore saved Holdings view mode preference (P1)
  try {
    const savedView = localStorage.getItem(HOLDINGS_VIEW_STORAGE_KEY);
    if (savedView === "consolidated" || savedView === "by_account") {
      state.holdingsFilter.view = savedView;
    }
  } catch {
    /* ignore */
  }

  $("holdings-view-account-btn")?.addEventListener("click", () => {
    if (state.holdingsFilter.view === "by_account") return;
    state.holdingsFilter.view = "by_account";
    try {
      localStorage.setItem(HOLDINGS_VIEW_STORAGE_KEY, "by_account");
    } catch {
      /* ignore */
    }
    renderAccountsList();
  });
  $("holdings-view-consolidated-btn")?.addEventListener("click", () => {
    if (state.holdingsFilter.view === "consolidated") return;
    state.holdingsFilter.view = "consolidated";
    try {
      localStorage.setItem(HOLDINGS_VIEW_STORAGE_KEY, "consolidated");
    } catch {
      /* ignore */
    }
    renderAccountsList();
  });

  $("holdings-mobile-import-btn")?.addEventListener("click", () => {
    const card = $("holdings-import-card");
    const btn = $("holdings-mobile-import-btn");
    if (!card || !btn) return;
    const nextOpen = card.dataset.mobileOpen !== "true";
    card.dataset.mobileOpen = nextOpen ? "true" : "false";
    btn.setAttribute("aria-expanded", nextOpen ? "true" : "false");
  });

  $("holdings-mobile-filters-btn")?.addEventListener("click", () => {
    const drawer = $("holdings-secondary-filters");
    const btn = $("holdings-mobile-filters-btn");
    if (!drawer || !btn) return;
    const nextOpen = drawer.dataset.filtersOpen !== "true";
    drawer.dataset.filtersOpen = nextOpen ? "true" : "false";
    btn.setAttribute("aria-expanded", nextOpen ? "true" : "false");
  });

  $("holdings-search")?.addEventListener("input", () => {
    state.holdingsFilter.q = $("holdings-search").value.trim().toLowerCase();
    renderAccountsList();
  });
  $("holdings-bucket-filter")?.addEventListener("change", () => {
    state.holdingsFilter.bucketId = $("holdings-bucket-filter").value;
    renderAccountsList();
  });
  $("holdings-tax-filter")?.addEventListener("change", () => {
    state.holdingsFilter.taxBucket = $("holdings-tax-filter").value;
    renderAccountsList();
  });
  $("holdings-flag-filter")?.addEventListener("change", () => {
    state.holdingsFilter.flag = $("holdings-flag-filter").value;
    renderAccountsList();
  });
  $("holdings-sort")?.addEventListener("change", () => {
    state.holdingsFilter.sort = $("holdings-sort").value;
    state.holdingsFilter.consolidatedSort = null;
    renderAccountsList();
  });
  $("holdings-filter-clear")?.addEventListener("click", () => {
    state.holdingsFilter = {
      ...state.holdingsFilter,
      q: "",
      bucketId: "",
      taxBucket: "",
      flag: "",
      sort: "value_desc",
      consolidatedSort: null,
    };
    if ($("holdings-search")) $("holdings-search").value = "";
    if ($("holdings-bucket-filter")) $("holdings-bucket-filter").value = "";
    if ($("holdings-tax-filter")) $("holdings-tax-filter").value = "";
    if ($("holdings-flag-filter")) $("holdings-flag-filter").value = "";
    if ($("holdings-sort")) $("holdings-sort").value = "value_desc";
    renderAccountsList();
  });
}

export function jumpToHoldingsFiltered({ taxBucket = null, bucketId = null, flag = null, q = null, view = null, resetOthers = true } = {}) {
  if (resetOthers) {
    state.holdingsFilter.q = "";
    state.holdingsFilter.bucketId = "";
    state.holdingsFilter.taxBucket = "";
    state.holdingsFilter.flag = "";
    if ($("holdings-search")) $("holdings-search").value = "";
    if ($("holdings-bucket-filter")) $("holdings-bucket-filter").value = "";
    if ($("holdings-tax-filter")) $("holdings-tax-filter").value = "";
    if ($("holdings-flag-filter")) $("holdings-flag-filter").value = "";
  }
  if (taxBucket !== null) {
    state.holdingsFilter.taxBucket = taxBucket;
    if ($("holdings-tax-filter")) $("holdings-tax-filter").value = taxBucket;
  }
  if (bucketId !== null) {
    state.holdingsFilter.bucketId = bucketId;
    if ($("holdings-bucket-filter")) $("holdings-bucket-filter").value = bucketId;
  }
  if (flag !== null) {
    state.holdingsFilter.flag = flag;
    if ($("holdings-flag-filter")) $("holdings-flag-filter").value = flag;
  }
  if (q !== null) {
    state.holdingsFilter.q = String(q).trim().toLowerCase();
    if ($("holdings-search")) $("holdings-search").value = String(q).trim();
  }
  if (view === "by_account" || view === "consolidated") {
    state.holdingsFilter.view = view;
    try {
      localStorage.setItem(HOLDINGS_VIEW_STORAGE_KEY, view);
    } catch {
      /* ignore */
    }
  }
  actions.setActiveTab("holdings");
  renderAccountsList();
}

export function renderHoldingsBucketFilterOptions() {
  const sel = $("holdings-bucket-filter");
  if (!sel) return;
  const prev = state.holdingsFilter.bucketId || "";
  sel.replaceChildren(el("option", { value: "", textContent: "All Buckets" }));
  const leaves = state.overview?.leaf_allocations || state.overview?.target_buckets || [];
  for (const b of leaves) {
    sel.append(el("option", { value: b.id, textContent: b.name }));
  }
  if (prev && leaves.some((b) => b.id === prev)) {
    sel.value = prev;
  } else {
    state.holdingsFilter.bucketId = "";
    sel.value = "";
  }
}

function matchesHoldingFilter(h, acc) {
  const { q, bucketId, taxBucket, flag } = state.holdingsFilter;
  if (bucketId) {
    const hasBucket = (h.splits || []).some((s) => s.bucket_id === bucketId);
    if (!hasBucket) return false;
  }
  if (taxBucket) {
    const tb = h.tax_bucket || acc?.tax_bucket || "";
    if (tb !== taxBucket) return false;
  }
  if (flag === "loss" && !(h.unrealized_gain_usd != null && Number(h.unrealized_gain_usd) < 0)) return false;
  if (flag === "core" && h.rebalance_policy === "attrition_only") return false;
  if (flag === "legacy" && h.rebalance_policy !== "attrition_only") return false;
  if (flag === "daf" && !h.daf_priority) return false;
  if (flag === "short_term" && !h.has_short_term_lots) return false;
  if (flag === "cash" && !(h.is_cash || h.asset_kind === "cash")) return false;
  if (flag === "unclassified" && (h.splits || []).length > 0) return false;

  if (q) {
    const bucketNames = (h.splits || []).map((s) => s.bucket_name || "").join(" ");
    const haystack = `${h.ticker || ""} ${h.name || ""} ${h.notes || ""} ${acc.name || ""} ${acc.institution || ""} ${acc.notes || ""} ${bucketNames}`.toLowerCase();
    if (!haystack.includes(q)) return false;
  }
  return true;
}

function sortHoldingsList(holdings) {
  const arr = [...holdings];
  const mode = state.holdingsFilter.sort || "value_desc";
  if (mode === "value_asc") {
    arr.sort((a, b) => Number(a.effective_value_usd || 0) - Number(b.effective_value_usd || 0));
  } else if (mode === "gain_desc") {
    arr.sort((a, b) => Number(b.unrealized_gain_usd ?? -Infinity) - Number(a.unrealized_gain_usd ?? -Infinity));
  } else if (mode === "gain_asc") {
    arr.sort((a, b) => Number(a.unrealized_gain_usd ?? Infinity) - Number(b.unrealized_gain_usd ?? Infinity));
  } else if (mode === "ticker_asc") {
    arr.sort((a, b) => String(a.ticker || a.name || "").localeCompare(String(b.ticker || b.name || "")));
  } else {
    arr.sort((a, b) => Number(b.effective_value_usd || 0) - Number(a.effective_value_usd || 0));
  }
  return arr;
}

/**
 * P1: Cross-Account Consolidated Holdings View (merges tickers across accounts).
 */
function renderConsolidatedHoldings(container, accounts, isFiltered) {
  const totalPortfolioUsd = Number(state.overview?.total_value_usd || 0);

  // Precompute cross-account tax-advantaged tickers over ALL unfiltered holdings so wash-sale warnings stay accurate under Taxable/Loss filters
  const taxAdvAccountsByTicker = new Map();
  for (const acc of accounts) {
    if (acc.tax_bucket === "taxable") continue;
    for (const h of acc.holdings || []) {
      if (h.is_cash || h.asset_kind === "cash") continue;
      const tkr = String(h.ticker || "").trim().toUpperCase();
      if (!tkr) continue;
      if (!taxAdvAccountsByTicker.has(tkr)) taxAdvAccountsByTicker.set(tkr, new Set());
      taxAdvAccountsByTicker.get(tkr).add(acc.name);
    }
  }

  const allHoldings = [];
  for (const acc of accounts) {
    for (const h of acc.holdings || []) {
      if (matchesHoldingFilter(h, acc)) {
        allHoldings.push({ h, acc });
      }
    }
  }
  const totalHoldings = accounts.reduce((acc, a) => acc + (a.holdings || []).length, 0);

  const grouped = new Map();
  for (const { h, acc } of allHoldings) {
    const normTicker = String(h.ticker || "").trim().toUpperCase();
    const key = normTicker || (h.is_cash ? "CASH" : String(h.symbol_key || h.name || h.id).toUpperCase());
    if (!grouped.has(key)) {
      grouped.set(key, {
        key,
        ticker: normTicker || (h.is_cash ? "CASH" : "—"),
        name: h.name || normTicker || "Cash / Money Market",
        primaryHolding: h,
        is_cash: Boolean(h.is_cash || h.asset_kind === "cash"),
        splits: h.splits || [],
        effective_value_usd: 0,
        shares: 0,
        hasShares: false,
        cost_basis_usd: 0,
        basisLots: 0,
        basisShares: 0,
        basisUsdWithShares: 0,
        unrealized_gain_usd: 0,
        gainLots: 0,
        totalLots: 0,
        hasLegacy: false,
        hasDaf: false,
        hasShortTerm: false,
        taxableLoss: false,
        inTaxAdv: false,
        notes: [],
        accounts: [],
      });
    }
    const g = grouped.get(key);
    const val = Number(h.effective_value_usd || 0);
    g.effective_value_usd += val;
    g.totalLots += 1;
    const trimmedNote = String(h.notes || "").trim();
    if (trimmedNote && !g.notes.includes(trimmedNote)) {
      g.notes.push(trimmedNote);
    }
    const hasValidShares = h.shares != null && Number.isFinite(Number(h.shares));
    const hasValidBasis = h.cost_basis_usd != null && Number.isFinite(Number(h.cost_basis_usd));
    if (hasValidShares) {
      g.shares += Number(h.shares);
      g.hasShares = true;
    }
    if (hasValidBasis) {
      g.cost_basis_usd += Number(h.cost_basis_usd);
      g.basisLots += 1;
      if (hasValidShares && Number(h.shares) > 0) {
        g.basisShares += Number(h.shares);
        g.basisUsdWithShares += Number(h.cost_basis_usd);
      }
    }
    if (h.unrealized_gain_usd != null && Number.isFinite(Number(h.unrealized_gain_usd))) {
      g.unrealized_gain_usd += Number(h.unrealized_gain_usd);
      g.gainLots += 1;
    }
    if (h.rebalance_policy === "attrition_only") g.hasLegacy = true;
    if (h.daf_priority) g.hasDaf = true;
    if (h.has_short_term_lots) g.hasShortTerm = true;
    if (acc.tax_bucket === "taxable" && h.unrealized_gain_usd != null && Number(h.unrealized_gain_usd) < -1) {
      g.taxableLoss = true;
    }
    if (acc.tax_bucket !== "taxable") g.inTaxAdv = true;

    const existingAcct = g.accounts.find((a) => a.id === acc.id);
    if (existingAcct) {
      existingAcct.value_usd += val;
    } else {
      g.accounts.push({
        id: acc.id,
        name: acc.name,
        tax_bucket: acc.tax_bucket,
        value_usd: val,
      });
    }
  }

  const activeSort = resolveConsolidatedSortState();
  const sortSpec = CONSOLIDATED_SORT_COLUMNS[activeSort.key] || CONSOLIDATED_SORT_COLUMNS.value;
  const rows = sortRows(
    Array.from(grouped.values()).map((g) => {
      const washAccounts =
        g.ticker && g.ticker !== "—" && taxAdvAccountsByTicker.has(g.ticker)
          ? Array.from(taxAdvAccountsByTicker.get(g.ticker))
          : [];
      return {
        ...g,
        shares: g.hasShares ? g.shares : null,
        cost_basis_usd: g.basisLots > 0 ? g.cost_basis_usd : null,
        basisPartial: g.basisLots > 0 && g.basisLots < g.totalLots,
        unrealized_gain_usd: g.gainLots > 0 ? g.unrealized_gain_usd : null,
        portfolio_pct: totalPortfolioUsd > 0 ? (g.effective_value_usd / totalPortfolioUsd) * 100 : 0,
        washAccounts,
        washOverlap: !g.is_cash && g.taxableLoss && (g.inTaxAdv || washAccounts.length > 0),
      };
    }),
    {
      getValue: sortSpec.getValue,
      type: sortSpec.type,
      direction: activeSort.direction,
    },
  );

  const summaryEl = $("holdings-filter-summary");
  const clearBtn = $("holdings-filter-clear");
  const totalFilteredUsd = rows.reduce((s, r) => s + r.effective_value_usd, 0);
  if (summaryEl) {
    summaryEl.textContent = isFiltered
      ? `Showing ${rows.length} consolidated ticker(s) (${allHoldings.length} of ${totalHoldings} lots · ${fmtUsd(totalFilteredUsd)})`
      : `${rows.length} consolidated holding(s) (${totalHoldings} lots across ${accounts.length} account(s))`;
  }
  if (clearBtn) clearBtn.hidden = !isFiltered;

  if (!rows.length) {
    container.append(
      el(
        "div",
        { className: "card" },
        el("p", { className: "muted", textContent: "No holdings match your current search or filters." }),
      ),
    );
    return;
  }

  const tbody = el("tbody");
  for (const r of rows) {
    const splitsSummary = (r.splits || []).map((s) => `${s.bucket_name} ${Math.round(s.weight_pct)}%`).join(" / ");
    const blendedPerShare = r.basisShares > 0 ? r.basisUsdWithShares / r.basisShares : null;
    const gainPct = r.cost_basis_usd != null && r.cost_basis_usd > 0 && r.unrealized_gain_usd != null
      ? (r.unrealized_gain_usd / r.cost_basis_usd) * 100
      : null;

    const tags = el("div", { className: "row-inline", style: { marginTop: "0.2rem" } });
    if (r.hasLegacy) tags.append(el("span", { className: "pill pill-info", textContent: "Legacy" }));
    if (r.hasDaf) tags.append(el("span", { className: "pill pill-ok" }, ...makeDafPillContent(true)));
    if (r.hasShortTerm) tags.append(el("span", { className: "pill pill-warm", textContent: "ST (<1yr)" }));
    if (r.washOverlap) {
      tags.append(
        el("span", {
          className: "pill pill-danger",
          title: r.washAccounts.length
            ? `Held at a taxable loss AND also held in ${r.washAccounts.join(", ")} (30-day IRA/Roth wash-sale risk)`
            : "Held at a taxable loss AND also held in a Tax-Deferred/Tax-Free account (30-day IRA/Roth wash-sale risk)",
          textContent: "Wash-Sale Overlap",
        }),
      );
    }

    const acctPills = el(
      "div",
      { className: "account-pills-wrap" },
      r.accounts
        .sort((a, b) => b.value_usd - a.value_usd)
        .map((a) =>
          el("span", {
            className: `pill account-pill-tag num ${taxBucketPillClass(a.tax_bucket)}`,
            title: `${a.name} (${taxBucketLabel(a.tax_bucket)}): ${fmtUsd(a.value_usd)}`,
            textContent: `${a.name} (${fmtUsd(a.value_usd)})`,
          }),
        ),
    );

    const mobileMetaParts = [];
    if (r.shares != null) mobileMetaParts.push(`${Number(r.shares).toLocaleString("en-US", { maximumFractionDigits: 3 })} shares`);
    if (splitsSummary) mobileMetaParts.push(splitsSummary);
    const mobileGainStr =
      r.unrealized_gain_usd != null
        ? `${fmtUsd(r.unrealized_gain_usd, true)}${gainPct != null ? ` (${fmtPct(gainPct, true)})` : ""}`
        : "";

    tbody.append(
      el(
        "tr",
        {},
        el(
          "th",
          { scope: "row", dataset: { sortValue: r.ticker !== "—" ? r.ticker : r.name } },
          el(
            "div",
            { className: "holding-th-row" },
            el(
              "div",
              { className: "holding-th-identity" },
              el("div", { className: "strong", textContent: r.ticker }),
              el("div", { className: "muted", style: { fontSize: "0.78rem", fontWeight: 400 }, textContent: r.name }),
            ),
            el(
              "div",
              { className: "holding-mobile-head-val num" },
              el("div", { className: "strong", textContent: fmtUsd(r.effective_value_usd) }),
              mobileGainStr
                ? el("div", {
                    className: r.unrealized_gain_usd >= 0 ? "text-ok" : "text-danger",
                    style: { fontSize: "0.76rem", fontWeight: 600 },
                    textContent: mobileGainStr,
                  })
                : null,
            ),
          ),
          mobileMetaParts.length
            ? el("div", { className: "holding-mobile-meta muted", textContent: mobileMetaParts.join(" · ") })
            : null,
          r.primaryHolding?.maturity_date
            ? el("div", {
                className: "muted num",
                style: { fontSize: "0.74rem", fontWeight: 500 },
                textContent: `Matures ${r.primaryHolding.maturity_date}${r.primaryHolding.coupon_pct != null ? ` · ${r.primaryHolding.coupon_pct}% coupon` : ""}`,
              })
            : null,
          r.notes.length
            ? el("div", { className: "entity-note holding-note", textContent: r.notes.join(" · ") })
            : null,
          tags.childNodes.length ? tags : null,
        ),
        el("td", { className: "holding-col-accounts", "data-label": "Accounts" }, acctPills),
        el(
          "td",
          { className: "holding-col-sleeve", "data-label": "Look-Through" },
          el("button", {
            type: "button",
            className: "btn btn-sm lookthrough-btn",
            title: "Edit look-through asset-class splits",
            textContent: splitsSummary || "Classify...",
            onClick: () => openClassifyDialog(r.primaryHolding),
          }),
        ),
        el("td", {
          className: "num holding-col-shares",
          "data-label": "Shares",
          dataset: { sortValue: r.shares != null ? String(r.shares) : "" },
          textContent: r.shares != null ? Number(r.shares).toLocaleString("en-US", { maximumFractionDigits: 3 }) : "—",
        }),
        el(
          "td",
          {
            className: "num holding-col-value",
            "data-label": "Total Value & %",
            dataset: { sortValue: String(r.effective_value_usd) },
          },
          el(
            "div",
            {},
            el("div", { className: "strong", textContent: fmtUsd(r.effective_value_usd) }),
            el("div", { className: "muted", style: { fontSize: "0.75rem" }, textContent: `${fmtPct(r.portfolio_pct)} of portfolio` }),
          ),
        ),
        el(
          "td",
          {
            className: "num holding-col-basis",
            "data-label": "Blended Basis",
            dataset: { sortValue: r.cost_basis_usd != null ? String(r.cost_basis_usd) : "" },
          },
          r.cost_basis_usd != null
            ? el(
                "div",
                {
                  title: r.basisPartial
                    ? `Cost basis tracked on ${r.basisLots} of ${r.totalLots} lots (per-share average uses tracked lots only)`
                    : undefined,
                },
                el("div", { textContent: `${fmtUsd(r.cost_basis_usd)}${r.basisPartial ? "*" : ""}` }),
                blendedPerShare != null
                  ? el("div", {
                      className: "muted",
                      style: { fontSize: "0.75rem" },
                      textContent: `${fmtUsd(blendedPerShare)}/sh avg${r.basisPartial ? " (tracked)" : ""}`,
                    })
                  : null,
              )
            : el("span", { className: "muted", textContent: "—" }),
        ),
        el(
          "td",
          {
            className: `num holding-col-gain ${r.unrealized_gain_usd == null ? "muted" : r.unrealized_gain_usd >= 0 ? "text-ok" : "text-danger"}`,
            "data-label": "Combined G/L",
            dataset: { sortValue: r.unrealized_gain_usd != null ? String(r.unrealized_gain_usd) : "" },
          },
          r.unrealized_gain_usd != null
            ? el(
                "div",
                {},
                el("div", { className: "strong", textContent: fmtUsd(r.unrealized_gain_usd, true) }),
                gainPct != null ? el("div", { style: { fontSize: "0.75rem" }, textContent: fmtPct(gainPct, true) }) : null,
              )
            : "—",
        ),
        el(
          "td",
          { className: "actions-cell holding-col-actions", "data-label": "Actions" },
          el(
            "div",
            { className: "row-inline holding-actions-bar" },
            el(
              "button",
              {
                type: "button",
                className: "btn btn-ai btn-sm ask-advisor-link",
                onClick: () => {
                  const acctStr = r.accounts.map((a) => `${a.name} [${taxBucketLabel(a.tax_bucket)}] ${fmtUsd(a.value_usd)}`).join(", ");
                  actions.openAdvisorWithPrompt(
                    `Analyze my consolidated ${r.ticker} position across accounts: total ${fmtUsd(r.effective_value_usd)} (${fmtPct(r.portfolio_pct)} of portfolio), combined unrealized G/L ${r.unrealized_gain_usd != null ? fmtUsd(r.unrealized_gain_usd, true) : "not tracked"}, held in ${acctStr}. Review cross-account tax placement, concentration, and any wash-sale overlap.`,
                  );
                },
              },
              makeRobotIcon(14),
              el("span", { textContent: "Ask" }),
            ),
            el("button", {
              type: "button",
              className: "btn btn-sm holding-mobile-classify-btn",
              textContent: "Classify",
              onClick: () => openClassifyDialog(r.primaryHolding),
            }),
            el("button", {
              type: "button",
              className: "btn btn-sm holding-mobile-accounts-btn",
              textContent: "By Account",
              onClick: () => jumpToHoldingsFiltered({ q: r.ticker !== "—" ? r.ticker : r.name, view: "by_account" }),
            }),
          ),
        ),
      ),
    );
  }

  const tableId = "consolidated-holdings-table";
  const table = el(
    "table",
    { id: tableId },
    el(
      "thead",
      {},
      el(
        "tr",
        {},
        makeConsolidatedSortHeader("Holding", { key: "ticker", type: "text", defaultDir: "ascending", activeSort, tableId }),
        el("th", { scope: "col", textContent: "Accounts" }),
        el("th", { scope: "col", textContent: "Sleeve" }),
        makeConsolidatedSortHeader("Shares", { key: "shares", type: "number", numeric: true, defaultDir: "descending", activeSort, tableId }),
        makeConsolidatedSortHeader("Value", { key: "value", type: "number", numeric: true, defaultDir: "descending", activeSort, tableId }),
        makeConsolidatedSortHeader("Basis", { key: "basis", type: "number", numeric: true, defaultDir: "descending", activeSort, tableId }),
        makeConsolidatedSortHeader("G/L", { key: "gain", type: "number", numeric: true, defaultDir: "descending", activeSort, tableId }),
        el("th", { scope: "col", className: "actions-col", textContent: "" }),
      ),
    ),
    tbody,
  );

  container.append(
    el(
      "div",
      { className: "card" },
      el(
        "div",
        { className: "card-header" },
        el(
          "div",
          {},
          el("h3", { textContent: "Consolidated Portfolio Holdings" }),
          el("p", {
            className: "muted",
            style: { fontSize: "0.82rem", marginTop: "0.15rem" },
            textContent: "Merged across accounts for concentration, blended basis, and wash-sale checks.",
          }),
        ),
        el("strong", { className: "num", style: { fontSize: "1.05rem" }, textContent: fmtUsd(totalFilteredUsd) }),
      ),
      el(
        "div",
        { className: "tb-table-wrapper table-wrapper stackable compact-table holdings-consolidated-table", tabIndex: 0, role: "region", "aria-label": "Consolidated holdings across all accounts" },
        table,
      ),
    ),
  );

  _consolidatedSortCtrl = wireSortableTable(table, {
    domSort: true,
    onSort: ({ key, direction }) => {
      state.holdingsFilter.consolidatedSort = { key, direction };
      const dropdownMatch =
        key === "value"
          ? direction === "ascending"
            ? "value_asc"
            : "value_desc"
          : key === "gain"
            ? direction === "ascending"
              ? "gain_asc"
              : "gain_desc"
            : key === "ticker" && direction === "ascending"
              ? "ticker_asc"
              : null;
      if (dropdownMatch) {
        state.holdingsFilter.sort = dropdownMatch;
        if ($("holdings-sort")) $("holdings-sort").value = dropdownMatch;
      }
    },
  });
}

export function renderAccountsList() {
  preserveViewportState($("workspace-main"), _renderAccountsListBody, { focusContainer: $("accounts-list") });
}

function _renderAccountsListBody() {
  clearConsolidatedSortController();
  const container = $("accounts-list");
  container.replaceChildren();
  const accounts = state.overview?.accounts || [];
  const toolbar = $("holdings-toolbar");
  if (toolbar) toolbar.hidden = accounts.length === 0;
  const importCard = $("holdings-import-card");
  if (importCard) importCard.dataset.empty = accounts.length === 0 ? "true" : "false";

  const activeSecondaryCount = [
    state.holdingsFilter.bucketId,
    state.holdingsFilter.taxBucket,
    state.holdingsFilter.flag,
    state.holdingsFilter.sort && state.holdingsFilter.sort !== "value_desc" ? state.holdingsFilter.sort : "",
  ].filter(Boolean).length;
  const filterBadge = $("holdings-mobile-filter-badge");
  if (filterBadge) {
    filterBadge.hidden = activeSecondaryCount === 0;
    const span = filterBadge.querySelector("span");
    if (span) span.textContent = String(activeSecondaryCount);
  }

  const isConsolidated = state.holdingsFilter.view === "consolidated";
  $("holdings-view-account-btn")?.setAttribute("aria-pressed", isConsolidated ? "false" : "true");
  $("holdings-view-consolidated-btn")?.setAttribute("aria-pressed", isConsolidated ? "true" : "false");

  if (!accounts.length) {
    container.append(
      el(
        "div",
        { className: "card" },
        el("p", { className: "muted", textContent: "No accounts yet. Upload a statement or add an account above." }),
      ),
    );
    return;
  }

  const isFiltered = Boolean(
    state.holdingsFilter.q || state.holdingsFilter.bucketId || state.holdingsFilter.taxBucket || state.holdingsFilter.flag,
  );
  if (isConsolidated) {
    renderConsolidatedHoldings(container, accounts, isFiltered);
    return;
  }

  const totalHoldings = accounts.reduce((acc, a) => acc + (a.holdings || []).length, 0);
  let shownHoldings = 0;
  let shownAccounts = 0;

  for (const acc of accounts) {
    const filteredHoldings = sortHoldingsList((acc.holdings || []).filter((h) => matchesHoldingFilter(h, acc)));
    if (isFiltered && filteredHoldings.length === 0) {
      continue;
    }
    shownAccounts += 1;
    shownHoldings += filteredHoldings.length;

    const snap = acc.latest_snapshot;
    const card = el("div", { className: "card" });

    const badges = [
      el("span", { className: `pill ${taxBucketPillClass(acc.tax_bucket)}`, textContent: taxBucketLabel(acc.tax_bucket) }),
      el("span", {
        className: `pill ${acc.is_auto_rebalancing ? "pill-info" : ""}`,
        title: acc.is_auto_rebalancing
          ? "Auto-rebalancing account: included in allocation totals, excluded from manual Buy/Sell trades (change in Edit Account)."
          : "Self-directed account: eligible for manual rebalance trades (change in Edit Account).",
        textContent: acc.is_auto_rebalancing ? "Auto-Rebalancing" : "Self-Directed",
      }),
    ];
    const metaParts = [];
    if (acc.institution) metaParts.push(acc.institution);
    if (acc.account_mask) metaParts.push(acc.account_mask);
    if (acc.as_of_date) metaParts.push(`As of ${acc.as_of_date}`);
    if (acc.is_stale) {
      badges.push(el("span", { className: "pill pill-warm", textContent: "Stale" }));
    }
    if (snap && snap.source_type === "interim_rebalance") {
      badges.push(el("span", { className: "pill pill-info", textContent: "Interim Rebalance" }));
    }
    if (metaParts.length) {
      badges.push(el("span", { className: "account-meta-inline muted num", textContent: metaParts.join(" · ") }));
    }

    const headerActions = el(
      "div",
      { className: "row-inline" },
      el("strong", { className: "num", style: { fontSize: "1.05rem" }, textContent: fmtUsd(acc.total_value_usd) }),
      el("button", {
        type: "button",
        className: "btn btn-sm",
        textContent: "+ Holding",
        onClick: () => openHoldingDialog(null, acc),
      }),
      el("button", {
        type: "button",
        className: "btn btn-sm",
        textContent: "History",
        title: "Inspect or delete dated snapshots for this account",
        onClick: () => openSnapshotsDialog(acc),
      }),
      el("button", {
        type: "button",
        className: "btn btn-sm",
        textContent: "Edit Account",
        onClick: () => openAccountDialog(acc),
      }),
    );

    if (snap && snap.has_raw_file) {
      headerActions.append(
        el("button", {
          type: "button",
          className: "btn btn-sm",
          textContent: "Purge Raw PDF/CSV",
          onClick: async () => {
            await api(`/api/snapshots/${snap.id}/purge-raw-file`, { method: "POST" });
            await actions.refreshOverview();
            showToast("Deleted raw statement file from disk.");
          },
        }),
      );
    }

    headerActions.append(
      el("button", {
        type: "button",
        className: "btn btn-ghost btn-sm text-danger",
        textContent: "Delete",
        onClick: async () => {
          const ok = await confirmAction({
            title: `Delete "${acc.name}"?`,
            body: "This permanently removes the account and all of its dated snapshots.",
            confirmLabel: "Delete Account",
            danger: true,
          });
          if (!ok) return;
          try {
            await api(`/api/accounts/${acc.id}`, { method: "DELETE" });
            await actions.refreshOverview();
            showToast(`Deleted account "${acc.name}".`);
          } catch (err) {
            showToast(err.message, true);
          }
        },
      }),
    );

    const accNote = String(acc.notes || "").trim();
    const visibleAccNote = accNote && accNote !== "[sample]" ? accNote : "";
    card.append(
      el(
        "div",
        { className: "card-header" },
        el(
          "div",
          {},
          el("h3", { textContent: acc.name }),
          el("div", { className: "row-inline", style: { marginTop: "0.3rem" } }, ...badges),
          visibleAccNote ? el("p", { className: "entity-note account-note", textContent: visibleAccNote }) : null,
        ),
        headerActions,
      ),
    );

    if (!filteredHoldings.length) {
      card.append(el("p", { className: "muted", textContent: "No holdings recorded yet." }));
    } else {
      const tbody = el("tbody");
      for (const h of filteredHoldings) {
        const splitsSummary = (h.splits || []).map((s) => `${s.bucket_name} ${Math.round(s.weight_pct)}%`).join(" / ");
        const isLegacy = h.rebalance_policy === "attrition_only";
        const tagEls = [];
        if (!h.is_cash) {
          tagEls.push(
            el("span", {
              className: `pill ${isLegacy ? "pill-info" : ""}`,
              textContent: isLegacy ? "Legacy" : "Core",
            }),
          );
          if (acc.tax_bucket === "taxable" && h.daf_priority) {
            tagEls.push(el("span", { className: "pill pill-ok" }, ...makeDafPillContent(true)));
          }
          if (acc.tax_bucket === "taxable") {
            tagEls.push(
              el("span", {
                className: `pill ${h.has_short_term_lots ? "pill-warm" : ""}`,
                textContent: h.has_short_term_lots ? "ST (<1yr)" : "LTCG",
              }),
            );
          }
        } else {
          tagEls.push(el("span", { className: "pill", textContent: "Cash" }));
        }
        const statusTagsCell = el("div", { className: "row-inline holding-status-tags" }, ...tagEls);

        const gainPct =
          h.cost_basis_usd != null && Number(h.cost_basis_usd) > 0 && h.unrealized_gain_usd != null
            ? (Number(h.unrealized_gain_usd) / Number(h.cost_basis_usd)) * 100
            : null;
        const mobileGainStr =
          h.unrealized_gain_usd != null
            ? `${fmtUsd(h.unrealized_gain_usd, true)}${gainPct != null ? ` (${fmtPct(gainPct, true)})` : ""}`
            : "";
        const mobileMetaParts = [];
        if (h.shares != null) mobileMetaParts.push(`${Number(h.shares).toLocaleString("en-US", { maximumFractionDigits: 3 })} shares`);
        if (splitsSummary) mobileMetaParts.push(splitsSummary);

        tbody.append(
          el(
            "tr",
            {},
            el(
              "th",
              { scope: "row" },
              el(
                "div",
                { className: "holding-th-row" },
                el(
                  "div",
                  { className: "holding-th-identity" },
                  el("div", { className: "strong", textContent: h.ticker || (h.is_cash ? "CASH" : "—") }),
                  el("div", { className: "muted", style: { fontSize: "0.78rem", fontWeight: 400 }, textContent: h.name }),
                ),
                el(
                  "div",
                  { className: "holding-mobile-head-val num" },
                  el("div", { className: "strong", textContent: fmtUsd(h.effective_value_usd) }),
                  mobileGainStr
                    ? el("div", {
                        className: h.unrealized_gain_usd >= 0 ? "text-ok" : "text-danger",
                        style: { fontSize: "0.76rem", fontWeight: 600 },
                        textContent: mobileGainStr,
                      })
                    : null,
                ),
              ),
              mobileMetaParts.length
                ? el("div", { className: "holding-mobile-meta muted num", textContent: mobileMetaParts.join(" · ") })
                : null,
              h.maturity_date
                ? el("div", {
                    className: "muted num",
                    style: { fontSize: "0.74rem", fontWeight: 500 },
                    textContent: `Matures ${h.maturity_date}${h.coupon_pct != null ? ` · ${h.coupon_pct}% coupon` : ""}`,
                  })
                : null,
              String(h.notes || "").trim()
                ? el("div", { className: "entity-note holding-note", textContent: String(h.notes).trim() })
                : null,
            ),
            el(
              "td",
              { className: "holding-col-sleeve", "data-label": "Look-Through" },
              el("button", {
                type: "button",
                className: "btn btn-sm lookthrough-btn",
                title: "Edit look-through asset-class splits",
                textContent: splitsSummary || "Classify...",
                onClick: () => openClassifyDialog(h),
              }),
            ),
            el("td", { className: "holding-col-tags", "data-label": "Tags" }, statusTagsCell),
            el("td", { className: "num holding-col-shares", "data-label": "Shares", textContent: h.shares != null ? Number(h.shares).toLocaleString("en-US", { maximumFractionDigits: 3 }) : "—" }),
            el(
              "td",
              { className: "num strong holding-col-value", "data-label": "Value" },
              el(
                "div",
                {},
                el("div", { textContent: fmtUsd(h.effective_value_usd) }),
                h.price_source === "live"
                  ? el("div", {
                      className: `num ${h.live_delta_usd >= 0 ? "text-ok" : "text-danger"}`,
                      style: { fontSize: "0.74rem", fontWeight: 500 },
                      textContent: `${fmtUsd(h.live_delta_usd, true)} live`,
                    })
                  : null,
              ),
            ),
            el(
              "td",
              { className: `num holding-col-gain ${h.unrealized_gain_usd == null ? "muted" : h.unrealized_gain_usd >= 0 ? "text-ok" : "text-danger"}`, "data-label": "Unrealized G/L" },
              h.unrealized_gain_usd != null ? fmtUsd(h.unrealized_gain_usd, true) : "—",
            ),
            el(
              "td",
              { className: "actions-cell holding-col-actions", "data-label": "Actions" },
              el(
                "div",
                { className: "row-inline holding-actions-bar" },
                el(
                  "button",
                  {
                    type: "button",
                    className: "btn btn-ai btn-sm ask-advisor-link",
                    title: `Ask AI Advisor about ${h.ticker || h.name}`,
                    "aria-label": `Ask AI Advisor about ${h.ticker || h.name}`,
                    onClick: () => {
                      const gainStr = h.unrealized_gain_usd != null ? `unrealized G/L ${fmtUsd(h.unrealized_gain_usd, true)}` : "no cost basis recorded";
                      actions.openAdvisorWithPrompt(
                        `Analyze my ${h.ticker || h.name} position (${fmtUsd(h.effective_value_usd)} in ${acc.name} [${taxBucketLabel(acc.tax_bucket)}], ${gainStr}). Review tax placement, concentration/overlap, and whether I should hold, trim, or gift it.`,
                      );
                    },
                  },
                  makeRobotIcon(14),
                  el("span", { textContent: "Ask" }),
                ),
                el("button", {
                  type: "button",
                  className: "btn btn-sm holding-mobile-classify-btn",
                  textContent: "Classify",
                  onClick: () => openClassifyDialog(h),
                }),
                el("button", {
                  type: "button",
                  className: "btn btn-ghost btn-sm holding-edit-btn",
                  textContent: "Edit",
                  onClick: () => openHoldingDialog(h, acc),
                }),
                el(
                  "button",
                  {
                    type: "button",
                    className: "btn-icon btn-icon-danger holding-del-btn",
                    "aria-label": `Delete ${h.ticker || h.name}`,
                    onClick: async () => {
                      const snapId = h.snapshot_id || snap?.id;
                      const backup = {
                        ticker: h.ticker || "",
                        name: h.name,
                        shares: h.shares,
                        price_usd: h.price_usd,
                        market_value_usd: h.market_value_usd,
                        cost_basis_usd: h.cost_basis_usd,
                        is_cash: Boolean(h.is_cash),
                        has_short_term_lots: Boolean(h.has_short_term_lots),
                        rebalance_policy: h.rebalance_policy || "normal",
                        daf_priority: Boolean(h.daf_priority),
                        notes: h.notes || "",
                      };
                      try {
                        await api(`/api/holdings/${h.id}`, { method: "DELETE" });
                        await actions.refreshOverview();
                        showToast(`Deleted ${h.ticker || h.name} from ${acc.name}`, {
                          tone: "warm",
                          durationMs: 5000,
                          onUndo: snapId
                            ? async () => {
                                await api(`/api/snapshots/${snapId}/holdings`, { method: "POST", body: backup });
                                await actions.refreshOverview();
                                showToast(`Restored ${h.ticker || h.name}.`, { tone: "ok" });
                              }
                            : null,
                        });
                      } catch (err) {
                        showToast(err.message, true);
                      }
                    },
                  },
                  makeUiIcon("close"),
                ),
              ),
            ),
          ),
        );
      }

      card.append(
        el(
          "div",
          { className: "table-wrapper stackable compact-table holdings-account-table", tabIndex: 0, role: "region", "aria-label": `${acc.name} holdings` },
          el(
            "table",
            {},
            el(
              "thead",
              {},
              el(
                "tr",
                {},
                el("th", { textContent: "Holding" }),
                el("th", { textContent: "Sleeve" }),
                el("th", { textContent: "Tags" }),
                el("th", { className: "num", textContent: "Shares" }),
                el("th", { className: "num", textContent: "Value" }),
                el("th", { className: "num", textContent: "G/L" }),
                el("th", { textContent: "" }),
              ),
            ),
            tbody,
          ),
        ),
      );
    }

    container.append(card);
  }

  const summaryEl = $("holdings-filter-summary");
  const clearBtn = $("holdings-filter-clear");
  if (summaryEl) {
    summaryEl.textContent = isFiltered
      ? `Showing ${shownHoldings} of ${totalHoldings} holding(s) across ${shownAccounts} account(s)`
      : `${totalHoldings} holding(s) across ${accounts.length} account(s)`;
  }
  if (clearBtn) clearBtn.hidden = !isFiltered;

  if (isFiltered && shownHoldings === 0) {
    container.append(
      el(
        "div",
        { className: "card" },
        el("p", { className: "muted", textContent: "No holdings match your current search or filters." }),
      ),
    );
  }
}
