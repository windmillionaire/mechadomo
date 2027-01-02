/* Overview dashboard rendering: Review Ribbon, KPIs, Legacy sleeve, Allocation, Guardrails, Runway, and 3-lens Portfolio X-Ray. */

import { wireSortableTable } from "toolbox-ui";
import {
  fmtPct,
  fmtUsd,
  renderAllocationBars,
  renderDonutChart,
  renderTimelineChart,
} from "../../charts.js";
import { api } from "../api.js";
import { $, el, guardrailStatusLabel, makeRobotIcon } from "../dom.js";
import { actions, state } from "../state.js";
import { renderOverviewReviewRibbon, renderPrintIpsDossier } from "./review_dossier.js";
import {
  renderFixedIncomeCard,
  renderTaxBucketSection,
  renderTaxOpportunitiesCard,
} from "./tax_income.js";

/** @type {Array<{ destroy: () => void }>} */
let _xraySortControllers = [];

function clearXraySortControllers() {
  for (const ctrl of _xraySortControllers) {
    ctrl?.destroy?.();
  }
  _xraySortControllers = [];
}

function makeSortHeader(label, { key, type = "text", numeric = false, defaultDir = "ascending", initialSort = "none" }) {
  const thAttrs = {
    scope: "col",
    className: numeric ? "num" : "",
    dataset: { sortKey: key, sortType: type, sortDefault: defaultDir },
  };
  if (initialSort === "ascending" || initialSort === "descending") {
    thAttrs["aria-sort"] = initialSort;
  }
  return el(
    "th",
    thAttrs,
    el(
      "button",
      { type: "button", className: "tb-sort-btn", dataset: { sortKey: key, sortDefault: defaultDir } },
      el("span", { textContent: label }),
    ),
  );
}

export function wireOverviewControls() {
  document.querySelectorAll(".xray-lens-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const lens = btn.getAttribute("data-xray-lens") || "fees";
      if (state.xrayLens === lens) return;
      state.xrayLens = lens;
      syncXrayLensVisibility();
    });
  });

  document.querySelectorAll(".xray-horizon-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const yrs = Number(chip.getAttribute("data-horizon")) || 10;
      if (state.xrayHorizonYears === yrs) return;
      state.xrayHorizonYears = yrs;
      document.querySelectorAll(".xray-horizon-chip").forEach((c) => {
        c.setAttribute("aria-pressed", Number(c.getAttribute("data-horizon")) === yrs ? "true" : "false");
      });
      if (state.overview) renderPortfolioXRayFees(state.overview);
    });
  });
}

function syncXrayLensVisibility() {
  const lens = state.xrayLens || "fees";
  document.querySelectorAll(".xray-lens-btn").forEach((b) => {
    b.setAttribute("aria-pressed", b.getAttribute("data-xray-lens") === lens ? "true" : "false");
  });
  const feesPane = $("xray-lens-fees");
  const stocksPane = $("xray-lens-stocks");
  const sectorsPane = $("xray-lens-sectors");
  if (feesPane) feesPane.hidden = lens !== "fees";
  if (stocksPane) stocksPane.hidden = lens !== "stocks";
  if (sectorsPane) sectorsPane.hidden = lens !== "sectors";
}

export async function refreshOverview() {
  const kpis = $("overview-kpis");
  if (kpis && !state.overview) {
    kpis.setAttribute("aria-busy", "true");
    kpis.classList.add("tb-skeleton");
  }
  state.overview = await api(`/api/portfolio/overview?pricing_mode=${state.pricingMode}`);
  state.bucketsDraft = structuredClone(state.overview.target_buckets || []);
  state.outsideAssetsDraft = structuredClone(state.overview.policy?.outside_assets || []);
  actions.renderAllFromOverview();
}

export function renderOverviewTab() {
  const ov = state.overview;
  $("empty-onboarding-card").hidden = ov.accounts.length > 0;
  renderOverviewReviewRibbon(ov);
  renderPrintIpsDossier(ov);

  // KPI strip (P2: separate Taxable G/L on KPI #3)
  const kpis = $("overview-kpis");
  kpis.removeAttribute("aria-busy");
  kpis.classList.remove("tb-skeleton");
  kpis.replaceChildren();
  const taxAdvPct = ov.tax_buckets
    .filter((tb) => tb.key !== "taxable")
    .reduce((acc, tb) => acc + Number(tb.pct || 0), 0);

  const hasLegacy = Number(ov.legacy_value_usd || 0) > 0;
  const outsideNetEquity = (ov.policy?.outside_assets || []).reduce(
    (acc, a) => acc + Math.max(0, Number(a.estimated_value_usd || 0) - Number(a.debt_usd || 0)),
    0,
  );
  const outsideNote = outsideNetEquity > 0 ? ` · +${fmtUsd(outsideNetEquity)} outside equity` : "";

  const taxableBasisHoldings = (ov.holdings || []).filter(
    (h) => h.tax_bucket === "taxable" && !h.is_cash && h.cost_basis_usd != null,
  );
  const hasTaxableBasis = taxableBasisHoldings.length > 0;
  const taxableGainUsd = taxableBasisHoldings.reduce((s, h) => s + Number(h.unrealized_gain_usd || 0), 0);
  const taxableBasisUsd = taxableBasisHoldings.reduce((s, h) => s + Number(h.cost_basis_usd || 0), 0);
  const taxableLossTotalUsd = taxableBasisHoldings
    .filter((h) => Number(h.unrealized_gain_usd || 0) < -1)
    .reduce((s, h) => s + Math.abs(Number(h.unrealized_gain_usd || 0)), 0);

  const liveDeltaSub =
    ov.pricing_mode === "live"
      ? `${fmtUsd(ov.live_delta_usd, true)} vs statements (${ov.live_priced_count}/${ov.total_quoted_eligible} live)`
      : "";
  const totalValueUsd = Number(ov.total_value_usd || 0);
  const allocationBaseUsd = Number(ov.allocation_base_usd ?? totalValueUsd);
  const hasPortfolioValue = totalValueUsd > 0;
  const hasAllocationBase = allocationBaseUsd > 0;
  const driftKpi = !hasPortfolioValue
    ? {
        label: "Drift Status",
        val: "No Holdings",
        valClass: "muted",
        sub: "Add holdings to measure drift against targets",
      }
    : !hasAllocationBase
      ? {
          label: "Core Drift Status",
          val: "—",
          valClass: "muted",
          sub: "All holdings are carved-out Legacy",
        }
      : {
          label: hasLegacy && ov.legacy_handling_mode === "carve_out" ? "Core Drift Status" : "Drift Status",
          val: ov.drift_count > 0 ? `${ov.drift_count} Out of Band` : "On Target",
          valClass: ov.drift_count > 0 ? "text-warm" : "text-ok",
          sub: `Band: ±${ov.policy.drift_abs_threshold_pct}% abs / ±${ov.policy.drift_rel_threshold_pct}% rel`,
        };

  const kpiCards = [
    {
      label: hasLegacy
        ? ov.pricing_mode === "live"
          ? "Estimated Live Net Worth"
          : "Total Investable Net Worth"
        : ov.pricing_mode === "live"
          ? "Estimated Live Value"
          : "Statement Value",
      val: fmtUsd(ov.total_value_usd),
      sub:
        (hasLegacy
          ? `Core ${fmtUsd(ov.core_value_usd)} · Legacy ${fmtUsd(ov.legacy_value_usd)} (${fmtPct(ov.legacy_pct_of_total)})` +
            (liveDeltaSub ? ` · ${liveDeltaSub}` : "")
          : liveDeltaSub || `${ov.accounts.length} account(s) · ${ov.holdings.length} holding(s)`) + outsideNote,
    },
    driftKpi,
    hasTaxableBasis
      ? {
          label: "Taxable Unrealized G/L",
          val: fmtUsd(taxableGainUsd, true),
          valClass: taxableGainUsd >= 0 ? "text-ok" : "text-danger",
          sub:
            `All accounts: ${ov.total_unrealized_gain_usd !== null ? fmtUsd(ov.total_unrealized_gain_usd, true) : "—"} · Taxable basis ${fmtUsd(taxableBasisUsd)}` +
            (taxableLossTotalUsd >= 1 ? ` · ${fmtUsd(taxableLossTotalUsd)} loss` : ""),
        }
      : {
          label: "Unrealized Gain / Loss",
          val: ov.total_unrealized_gain_usd !== null ? fmtUsd(ov.total_unrealized_gain_usd, true) : "—",
          valClass:
            ov.total_unrealized_gain_usd === null
              ? ""
              : ov.total_unrealized_gain_usd >= 0
                ? "text-ok"
                : "text-danger",
          sub:
            ov.total_cost_basis_usd !== null
              ? `Tracked cost basis: ${fmtUsd(ov.total_cost_basis_usd)}`
              : "Add cost basis to estimate tax impact",
        },
    {
      label: "Tax-Advantaged Share",
      val: fmtPct(taxAdvPct),
      sub: "IRA / 401(k) / Roth / HSA room for $0-tax rebalances",
    },
  ];
  for (const k of kpiCards) {
    kpis.append(
      el(
        "div",
        { className: "kpi-card" },
        el("span", { className: "kpi-label", textContent: k.label }),
        el("span", { className: `kpi-val num ${k.valClass || ""}`, textContent: k.val }),
        el("span", { className: "kpi-sub", textContent: k.sub }),
      ),
    );
  }

  // P6: Conditional Financial Runway & Combined Net Worth Card
  renderFinancialRunwayCard(ov);

  // Dedicated Legacy / Attrition-Only Sleeve card (shown only when user marks legacy holdings)
  const legCard = $("overview-legacy-card");
  legCard.replaceChildren();
  const ls = ov.legacy_summary;
  if (ls && Number(ls.total_value_usd || 0) > 0) {
    legCard.hidden = false;
    const trendBadge =
      ls.attrition_delta_pct != null
        ? el("span", {
            className: `pill num ${ls.attrition_delta_pct <= 0 ? "pill-ok" : "pill-warm"}`,
            textContent: `Attrition Trend: ${fmtPct(ls.attrition_delta_pct, true)} of Net Worth`,
          })
        : null;
    legCard.append(
      el(
        "div",
        { className: "card-header" },
        el(
          "div",
          {},
          el(
            "div",
            { className: "row-inline" },
            el("h3", { textContent: "Legacy / Attrition-Only Sleeve" }),
            el("span", { className: "pill pill-info num", textContent: `${fmtUsd(ls.total_value_usd)} · ${fmtPct(ls.pct_of_total)} of Net Worth` }),
            trendBadge,
          ),
          el("p", {
            className: "muted",
            style: { fontSize: "0.84rem", marginTop: "0.2rem" },
            textContent:
              ov.legacy_handling_mode === "carve_out"
                ? "Carved out from Core targets and flyer caps. Excluded from auto-sells; preferred for DAF gifting."
                : "Included in Total targets (Count & Dilute), excluded from auto-sells; preferred for DAF gifting.",
          }),
        ),
        el("button", {
          type: "button",
          className: "btn btn-sm",
          textContent: "Plan DAF Gift / Cash Attrition",
          onClick: () => actions.setActiveTab("rebalance"),
        }),
      ),
      el(
        "div",
        { className: "table-wrapper stackable", tabIndex: 0, role: "region", "aria-label": "Legacy attrition holdings" },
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
              el("th", { className: "num", textContent: "Value" }),
              el("th", { className: "num", textContent: "% of Total Net Worth" }),
              el("th", { className: "num", textContent: "Unrealized Gain" }),
              el("th", { textContent: "DAF Priority" }),
            ),
          ),
          el(
            "tbody",
            {},
            (ls.holdings || []).map((lh) =>
              el(
                "tr",
                {},
                el("th", { scope: "row" }, el("strong", { textContent: lh.ticker }), el("span", { className: "muted", style: { marginLeft: "0.45rem", fontSize: "0.82rem", fontWeight: 400 }, textContent: lh.accounts.join(", ") })),
                el("td", { className: "num strong", "data-label": "Value", textContent: fmtUsd(lh.value_usd) }),
                el("td", { className: "num", "data-label": "% of Net Worth", textContent: fmtPct(lh.pct_of_total) }),
                el("td", { className: "num text-ok", "data-label": "Unrealized Gain", textContent: lh.unrealized_gain_usd != null ? fmtUsd(lh.unrealized_gain_usd, true) : "—" }),
                el("td", { "data-label": "DAF Priority" }, lh.daf_priority ? el("span", { className: "pill pill-ok", textContent: "DAF Priority" }) : el("span", { className: "muted", textContent: "Attrition-Only" })),
              ),
            ),
          ),
        ),
      ),
    );
  } else {
    legCard.hidden = true;
  }

  // Callouts
  const calloutBox = $("overview-callouts");
  calloutBox.replaceChildren();
  for (const c of ov.callouts || []) {
    calloutBox.append(
      el(
        "div",
        { className: `callout ${c.severity}` },
        el("strong", { textContent: c.title }),
        el("span", { textContent: c.body }),
      ),
    );
  }

  const baseNote =
    hasLegacy && ov.legacy_handling_mode === "carve_out"
      ? ` · Manageable Core ${fmtUsd(ov.core_value_usd)} (Legacy ${fmtUsd(ov.legacy_value_usd)} carved out)`
      : "";
  $("overview-pricing-caption").textContent =
    (ov.pricing_mode === "live"
      ? `Live delayed quotes (${ov.live_priced_count}/${ov.total_quoted_eligible} quoted positions refreshed)`
      : "Statement-verified balances") + baseNote;

  renderAllocationBars($("overview-alloc-bars"), ov.allocations, {
    isEmpty: !hasAllocationBase,
    onAskAdvisor: (bucket) => {
      actions.openAdvisorWithPrompt(
        `Analyze my ${bucket.name} allocation (currently ${fmtPct(bucket.actual_pct)} / ${fmtUsd(bucket.actual_usd)} vs target ${fmtPct(bucket.target_pct)}, drift ${fmtPct(bucket.drift_pct, true)} / ${fmtUsd(bucket.drift_usd, true)}). What is the most tax-efficient way to bring this bucket closer to target?`,
      );
    },
  });
  // Make leaf allocation bar rows clickable to jump straight to Holdings filtered by bucket
  const allocRows = Array.from($("overview-alloc-bars").querySelectorAll(".alloc-bar-row"));
  const leafByName = new Map((ov.leaf_allocations || []).map((b) => [b.name, b.id]));
  allocRows.forEach((row) => {
    const titleEl = row.querySelector(".alloc-bar-name strong");
    const bId = titleEl ? leafByName.get(titleEl.textContent) : null;
    if (bId && !row.classList.contains("is-parent")) {
      row.classList.add("clickable");
      row.title = `Click to view ${titleEl.textContent} holdings`;
      row.addEventListener("click", () => {
        actions.jumpToHoldingsFiltered({ bucketId: bId, resetOthers: true });
      });
    }
  });
  renderDonutChart($("overview-donut"), ov.leaf_allocations, ov.allocation_base_usd || ov.total_value_usd);
  const donutCount = $("overview-donut-count");
  if (donutCount) {
    const nLeaves = (ov.leaf_allocations || []).length;
    donutCount.textContent = nLeaves ? `${nLeaves} ${nLeaves === 1 ? "sleeve" : "sleeves"}` : "";
  }
  renderTaxBucketSection(ov);
  renderTaxOpportunitiesCard(ov);
  renderFixedIncomeCard(ov);

  // Guardrails
  const grBox = $("overview-guardrails");
  grBox.replaceChildren();
  for (const g of ov.guardrails || []) {
    const pillCls = g.status === "breach" ? "pill-danger" : g.status === "warn" ? "pill-warm" : "pill-ok";
    grBox.append(
      el(
        "div",
        { className: "guardrail-card" },
        el(
          "div",
          { className: "row-between" },
          el("strong", { textContent: g.label }),
          el("span", { className: `pill ${pillCls}`, textContent: guardrailStatusLabel(g.status) }),
        ),
        el("span", { className: "muted num", textContent: g.detail }),
      ),
    );
  }

  renderTimelineChart($("overview-timeline"), ov.timeline, {
    totalAccounts: (ov.accounts || []).length,
  });
  renderPortfolioXRay(ov);
}

function renderPortfolioXRay(ov) {
  clearXraySortControllers();
  syncXrayLensVisibility();

  const fee = ov.fee_summary || {};
  const topStocks = ov.top_underlying_stocks || [];
  const subEl = $("xray-subtitle");
  if (subEl) {
    const parts = [];
    if (Number(ov.total_value_usd || 0) > 0) {
      parts.push(
        `Weighted ER ${Number(fee.weighted_expense_ratio_pct || 0).toFixed(2)}% (${fmtUsd(fee.annual_fee_usd || 0)}/yr)`,
      );
      if (topStocks.length) {
        parts.push(`Top stock: ${topStocks[0].ticker} ${fmtPct(topStocks[0].effective_pct)} effective`);
      }
    } else {
      parts.push("Add holdings to inspect weighted fees, look-through stock overlap, and sectors.");
    }
    subEl.textContent = parts.join(" · ");
  }

  renderPortfolioXRayFees(ov);
  renderPortfolioXRayStocks(ov);
  renderPortfolioXRaySectors(ov);
}

function renderPortfolioXRayFees(ov) {
  const statsEl = $("xray-fee-stats");
  const covEl = $("xray-er-coverage");
  const wrap = $("xray-fees-table-wrap");
  if (!statsEl || !wrap) return;

  const fee = ov.fee_summary || {};
  const rows = fee.holdings || [];
  const horizon = state.xrayHorizonYears || 10;
  const dragMap = fee.compounded_drag || {};
  const drag = dragMap[String(horizon)] || { vs_zero_usd: 0, vs_benchmark_usd: 0 };
  const wtdEr = Number(fee.weighted_expense_ratio_pct || 0);
  const bps = Math.round(wtdEr * 100);
  const erTone = wtdEr > 0.25 ? "text-warm" : "text-ok";

  document.querySelectorAll(".xray-horizon-chip").forEach((c) => {
    c.setAttribute("aria-pressed", Number(c.getAttribute("data-horizon")) === horizon ? "true" : "false");
  });

  statsEl.replaceChildren(
    ...[
      {
        lbl: "Weighted Expense Ratio",
        val: `${wtdEr.toFixed(2)}%`,
        sub: `${bps} bps · Benchmark 5 bps (0.05%)`,
        cls: erTone,
      },
      {
        lbl: "Annual Fund Fee Cost",
        val: `${fmtUsd(fee.annual_fee_usd || 0)}/yr`,
        sub: "Paid quietly inside fund NAVs",
        cls: erTone,
      },
      {
        lbl: `${horizon}-Yr Compounded Drag`,
        val: `-${fmtUsd(drag.vs_zero_usd || 0)}`,
        sub: `${fmtUsd(drag.vs_benchmark_usd || 0)} excess vs 0.05% index mix`,
        cls: Number(drag.vs_benchmark_usd || 0) > 2500 ? "text-warm" : "text-ok",
      },
    ].map((s) =>
      el(
        "div",
        { className: "xray-stat-well" },
        el("span", { className: "kpi-label", textContent: s.lbl }),
        el("span", { className: `xray-stat-val num ${s.cls}`, textContent: s.val }),
        el("span", { className: "kpi-sub", textContent: s.sub }),
      ),
    ),
  );

  if (covEl) {
    const covPct = Number(fee.er_coverage_pct || 0);
    covEl.className = `pill num ${covPct >= 95 ? "pill-ok" : "pill-warm"}`;
    covEl.textContent = `${covPct.toFixed(0)}% of value priced`;
  }

  wrap.replaceChildren();
  if (!rows.length) {
    wrap.append(el("p", { className: "muted", textContent: "No holdings to analyze yet." }));
    return;
  }

  const holdingById = new Map((ov.holdings || []).map((h) => [h.id, h]));
  const tbody = el("tbody");
  for (const r of rows) {
    const erKnown = r.expense_ratio_pct != null;
    const erVal = erKnown ? Number(r.expense_ratio_pct) : null;
    const erBadgeCls = !erKnown ? "pill-warm" : erVal >= 0.4 ? "pill-warm" : erVal === 0 ? "" : "pill-ok";
    const fullHolding = holdingById.get(r.id) || {
      symbol_key: r.symbol_key,
      ticker: r.ticker,
      name: r.name,
      asset_kind: r.asset_kind,
      expense_ratio_pct: r.expense_ratio_pct,
      splits: [],
      sector: "",
    };

    tbody.append(
      el(
        "tr",
        {},
        el(
          "th",
          { scope: "row", dataset: { sortValue: r.ticker || r.name } },
          el("div", { className: "strong", textContent: r.ticker || r.name }),
          el("div", { className: "muted", style: { fontSize: "0.76rem", fontWeight: 400 }, textContent: r.name }),
        ),
        el("td", { "data-label": "Account", textContent: r.account_name }),
        el("td", { className: "num", "data-label": "Value", dataset: { sortValue: String(r.value_usd) }, textContent: fmtUsd(r.value_usd) }),
        el(
          "td",
          {
            className: "num",
            "data-label": "Expense Ratio",
            dataset: { sortValue: erKnown ? String(erVal) : "" },
          },
          el("span", {
            className: `pill num ${erBadgeCls}`,
            textContent: erKnown ? `${erVal.toFixed(2)}%` : "Missing",
          }),
        ),
        el("td", {
          className: "num strong",
          "data-label": "Annual Cost",
          dataset: { sortValue: String(r.annual_fee_usd) },
          textContent: erKnown ? `${fmtUsd(r.annual_fee_usd)}/yr` : "—",
        }),
        el("td", {
          className: `num ${Number(r.fee_share_pct) >= 40 ? "text-warm strong" : "muted"}`,
          "data-label": "Share of Fees",
          dataset: { sortValue: String(r.fee_share_pct) },
          textContent: erKnown ? `${Number(r.fee_share_pct).toFixed(0)}%` : "—",
        }),
        el(
          "td",
          { className: "actions-col", "data-label": "Edit" },
          el("button", {
            type: "button",
            className: "btn btn-sm",
            textContent: "Edit ER",
            onClick: () => actions.openClassifyDialog(fullHolding),
          }),
        ),
      ),
    );
  }

  const table = el(
    "table",
    {},
    el(
      "thead",
      {},
      el(
        "tr",
        {},
        makeSortHeader("Fund / Security", { key: "ticker", type: "text" }),
        makeSortHeader("Account", { key: "account", type: "text" }),
        makeSortHeader("Value", { key: "value", type: "number", numeric: true, defaultDir: "descending" }),
        makeSortHeader("Expense Ratio", { key: "er", type: "number", numeric: true, defaultDir: "descending" }),
        makeSortHeader("Annual Cost", { key: "annual_fee", type: "number", numeric: true, defaultDir: "descending", initialSort: "descending" }),
        makeSortHeader("Share of Fees", { key: "share", type: "number", numeric: true, defaultDir: "descending" }),
        el("th", { scope: "col", className: "actions-col", textContent: "" }),
      ),
    ),
    tbody,
  );
  wrap.append(
    el("div", { className: "tb-table-wrapper stackable compact-table xray-fees-table", tabIndex: 0, role: "region", "aria-label": "Fund expense ratios and annual fee drag" }, table),
  );
  _xraySortControllers.push(wireSortableTable(table));
}

function renderPortfolioXRayStocks(ov) {
  const wrap = $("xray-stocks-table-wrap");
  const capBadge = $("xray-single-cap-badge");
  if (!wrap) return;
  const maxSingleCap = Number(ov.policy?.max_single_stock_pct || 2.5);
  if (capBadge) {
    capBadge.className = "pill pill-warm num";
    capBadge.textContent = `Single-stock policy cap: ${maxSingleCap.toFixed(1)}% direct`;
  }

  wrap.replaceChildren();
  const stocks = ov.top_underlying_stocks || [];
  if (!stocks.length) {
    wrap.append(
      el("p", {
        className: "muted",
        textContent: "Add equity funds or direct stocks to inspect look-through stock intersection.",
      }),
    );
    return;
  }

  const maxEff = Math.max(0.1, ...stocks.map((s) => Number(s.effective_pct || 0)));
  const tbody = el("tbody");
  for (const s of stocks) {
    const dirW = Math.min(100, (Number(s.direct_pct || 0) / maxEff) * 100);
    const indW = Math.min(100 - dirW, (Number(s.indirect_pct || 0) / maxEff) * 100);
    const capPill = s.exceeds_single_stock_cap
      ? el("span", { className: "pill pill-warm num", textContent: `Direct > ${maxSingleCap.toFixed(1)}%` })
      : s.approaching_single_stock_cap
        ? el("span", { className: "pill pill-warm num", textContent: "Near direct cap" })
        : null;

    tbody.append(
      el(
        "tr",
        {},
        el(
          "th",
          { scope: "row", dataset: { sortValue: s.ticker } },
          el("div", { className: "row-inline" }, el("strong", { textContent: s.ticker }), capPill),
          el("div", { className: "muted", style: { fontSize: "0.76rem", fontWeight: 400 }, textContent: s.name }),
        ),
        el(
          "td",
          { "data-label": "Effective Mix" },
          el(
            "div",
            {
              className: "tb-stacked-bar xray-mix-bar",
              title: `Direct ${fmtPct(s.direct_pct)} + Indirect ${fmtPct(s.indirect_pct)}`,
            },
            dirW > 0
              ? el("span", { className: "tb-stacked-seg", dataset: { series: "1" }, style: { "--seg": `${dirW.toFixed(1)}%` } })
              : null,
            indW > 0
              ? el("span", { className: "tb-stacked-seg", dataset: { series: "2" }, style: { "--seg": `${indW.toFixed(1)}%` } })
              : null,
          ),
        ),
        el("td", {
          className: "num",
          "data-label": "Direct",
          dataset: { sortValue: String(s.direct_usd) },
          textContent: Number(s.direct_usd) > 0 ? fmtUsd(s.direct_usd) : "—",
        }),
        el("td", {
          className: "num muted",
          "data-label": "Indirect ETFs",
          dataset: { sortValue: String(s.indirect_usd) },
          textContent: Number(s.indirect_usd) > 0 ? fmtUsd(s.indirect_usd) : "—",
        }),
        el(
          "td",
          {
            className: "num strong",
            "data-label": "Effective Total",
            dataset: { sortValue: String(s.effective_usd) },
          },
          el("span", { textContent: `${fmtPct(s.effective_pct)} ` }),
          el("span", { className: "muted", style: { fontWeight: 400 }, textContent: `(${fmtUsd(s.effective_usd)})` }),
        ),
        el(
          "td",
          { "data-label": "Sources" },
          el(
            "div",
            { className: "row-inline" },
            (s.sources || []).map((src) => el("span", { className: "pill", textContent: src })),
          ),
        ),
      ),
    );
  }

  const table = el(
    "table",
    {},
    el(
      "thead",
      {},
      el(
        "tr",
        {},
        makeSortHeader("Stock", { key: "ticker", type: "text" }),
        el("th", { scope: "col", textContent: "Effective Mix" }),
        makeSortHeader("Direct", { key: "direct", type: "number", numeric: true, defaultDir: "descending" }),
        makeSortHeader("Indirect", { key: "indirect", type: "number", numeric: true, defaultDir: "descending" }),
        makeSortHeader("Effective Total", { key: "effective", type: "number", numeric: true, defaultDir: "descending", initialSort: "descending" }),
        el("th", { scope: "col", textContent: "Sources" }),
      ),
    ),
    tbody,
  );
  const mobileCards = el(
    "div",
    { className: "xray-stocks-mobile" },
    stocks.map((s) => {
      const dirW = Math.min(100, (Number(s.direct_pct || 0) / maxEff) * 100);
      const indW = Math.min(100 - dirW, (Number(s.indirect_pct || 0) / maxEff) * 100);
      const capPill = s.exceeds_single_stock_cap
        ? el("span", { className: "pill pill-warm num", textContent: `> ${maxSingleCap.toFixed(1)}% cap` })
        : s.approaching_single_stock_cap
          ? el("span", { className: "pill pill-warm", textContent: "Near cap" })
          : null;
      const breakdownParts = [];
      if (Number(s.direct_usd) > 0) breakdownParts.push(`Direct ${fmtUsd(s.direct_usd)}`);
      if (Number(s.indirect_usd) > 0) {
        breakdownParts.push(
          Number(s.direct_usd) > 0 ? `Indirect ${fmtUsd(s.indirect_usd)}` : `Indirect ${fmtUsd(s.indirect_usd)} (ETF overlap)`,
        );
      }
      return el(
        "div",
        { className: "xray-stock-card" },
        el(
          "div",
          { className: "xray-stock-card-head" },
          el(
            "div",
            { className: "row-inline", style: { minWidth: "0" } },
            el("strong", { textContent: s.ticker }),
            capPill || (s.name && s.name !== s.ticker ? el("span", { className: "muted xray-stock-name", textContent: s.name }) : null),
          ),
          el(
            "div",
            { className: "num", style: { flexShrink: 0 } },
            el("strong", { textContent: `${fmtPct(s.effective_pct)} ` }),
            el("span", { className: "muted", textContent: `(${fmtUsd(s.effective_usd)})` }),
          ),
        ),
        el(
          "div",
          {
            className: "tb-stacked-bar xray-mix-bar-full",
            title: `Direct ${fmtPct(s.direct_pct)} + Indirect ${fmtPct(s.indirect_pct)}`,
          },
          dirW > 0
            ? el("span", { className: "tb-stacked-seg", dataset: { series: "1" }, style: { "--seg": `${dirW.toFixed(1)}%` } })
            : null,
          indW > 0
            ? el("span", { className: "tb-stacked-seg", dataset: { series: "2" }, style: { "--seg": `${indW.toFixed(1)}%` } })
            : null,
        ),
        el(
          "div",
          { className: "xray-stock-card-meta muted" },
          el("span", { className: "num", textContent: breakdownParts.join(" · ") }),
          (s.sources || []).length ? el("span", { className: "xray-stock-sources", textContent: (s.sources || []).join(", ") }) : null,
        ),
      );
    }),
  );
  wrap.append(
    el("div", { className: "tb-table-wrapper stackable compact-table xray-stocks-desktop", tabIndex: 0, role: "region", "aria-label": "Look-through top underlying stocks" }, table),
    mobileCards,
  );
  _xraySortControllers.push(wireSortableTable(table));
}

function renderPortfolioXRaySectors(ov) {
  const secBox = $("overview-sectors");
  if (!secBox) return;
  secBox.replaceChildren();
  const hasLegacy = Number(ov.legacy_value_usd || 0) > 0;
  const totalSecMap = new Map((ov.total_sector_exposure || []).map((s) => [s.sector, s]));
  const secRows = hasLegacy && ov.legacy_handling_mode === "carve_out" ? (ov.total_sector_exposure || []) : (ov.sector_exposure || []);
  const coreSecMap = new Map((ov.sector_exposure || []).map((s) => [s.sector, s]));
  if (!secRows.length) {
    secBox.append(el("p", { className: "muted", textContent: "Refresh prices/analytics or classify holdings to view look-through sector weights." }));
    return;
  }
  const showBoth = hasLegacy && ov.legacy_handling_mode === "carve_out";
  if (showBoth) {
    secBox.append(
      el("p", {
        className: "muted",
        style: { fontSize: "0.78rem", marginBottom: "0.45rem" },
        textContent: "Core % excludes carved-out Legacy holdings; Total % includes all accounts.",
      }),
    );
  }
  const table = el(
    "table",
    {},
    el(
      "thead",
      {},
      el(
        "tr",
        {},
        makeSortHeader("Sector", { key: "sector", type: "text" }),
        makeSortHeader("Total $", { key: "value", type: "number", numeric: true, defaultDir: "descending" }),
        showBoth ? makeSortHeader("Core %", { key: "core_pct", type: "number", numeric: true, defaultDir: "descending" }) : null,
        makeSortHeader(showBoth ? "Total %" : "Weight", { key: "weight", type: "number", numeric: true, defaultDir: "descending", initialSort: "descending" }),
      ),
    ),
    el(
      "tbody",
      {},
      secRows.map((s) => {
        const cRow = coreSecMap.get(s.sector);
        const tRow = totalSecMap.get(s.sector) || s;
        return el(
          "tr",
          {},
          el("th", { scope: "row", textContent: s.sector }),
          el("td", { className: "num", "data-label": "Total $", dataset: { sortValue: String(tRow.value_usd) }, textContent: fmtUsd(tRow.value_usd) }),
          showBoth
            ? el("td", {
                className: "num muted",
                "data-label": "Core %",
                dataset: { sortValue: String(cRow ? cRow.pct : 0) },
                textContent: cRow ? fmtPct(cRow.pct) : "0.0%",
              })
            : null,
          el("td", {
            className: "num strong",
            "data-label": showBoth ? "Total %" : "Weight",
            dataset: { sortValue: String(tRow.pct) },
            textContent: fmtPct(tRow.pct),
          }),
        );
      }),
    ),
  );
  secBox.append(
    el("div", { className: "tb-table-wrapper stackable", tabIndex: 0, role: "region", "aria-label": "Look-through sector exposure" }, table),
  );
  _xraySortControllers.push(wireSortableTable(table));
}

export function computeFixedIncomeAndCashUsd(ov) {
  return (ov.holdings || [])
    .filter((h) => {
      if (h.is_cash) return true;
      if (h.asset_kind === "bond" || h.asset_kind === "cash") return true;
      return (h.splits || []).some((sp) => {
        const nm = String(sp.bucket_name || "").toLowerCase();
        return nm.includes("bond") || nm.includes("treasur") || nm.includes("tips") || nm.includes("cash");
      });
    })
    .reduce((sum, h) => sum + Number(h.effective_value_usd || 0), 0);
}

/**
 * P6: Conditional Financial Runway & Combined Net Worth Card on Overview.
 */
export function renderFinancialRunwayCard(ov) {
  const card = $("overview-runway-card");
  if (!card) return;
  card.replaceChildren();

  const policy = ov.policy || {};
  const annualSpending = Number(policy.annual_spending_usd || 0);
  const otherIncome = Number(policy.other_annual_income_usd || 0);
  const outsideAssets = policy.outside_assets || [];
  if (annualSpending <= 0 && outsideAssets.length === 0) {
    card.hidden = true;
    return;
  }

  card.hidden = false;
  const totalOutsideVal = outsideAssets.reduce((s, a) => s + Number(a.estimated_value_usd || 0), 0);
  const totalOutsideDebt = outsideAssets.reduce((s, a) => s + Number(a.debt_usd || 0), 0);
  const netOutsideEquity = Math.max(0, totalOutsideVal - totalOutsideDebt);
  const totalInvestable = Number(ov.total_value_usd || 0);
  const coreInvestable = Number(ov.core_value_usd || totalInvestable);
  const combinedNetWorth = totalInvestable + netOutsideEquity;
  const hasLegacyCarve = Math.abs(coreInvestable - totalInvestable) > 1;

  const netDraw = Math.max(0, annualSpending - otherIncome);
  const wrTotalPct = annualSpending > 0 && totalInvestable > 0 ? (netDraw / totalInvestable) * 100 : null;
  const wrCorePct = annualSpending > 0 && coreInvestable > 0 ? (netDraw / coreInvestable) * 100 : null;
  const fiCashUsd = computeFixedIncomeAndCashUsd(ov);
  const runwayYears = annualSpending > 0 && netDraw > 0 ? fiCashUsd / netDraw : null;

  const wrTone =
    wrTotalPct == null
      ? ""
      : wrTotalPct <= 3.5
        ? "text-ok"
        : wrTotalPct <= 4.5
          ? "text-warm"
          : "text-danger";
  const runwayTone =
    annualSpending <= 0
      ? ""
      : netDraw === 0 || (runwayYears != null && runwayYears >= 5)
        ? "text-ok"
        : runwayYears != null && runwayYears >= 2
          ? "text-warm"
          : "text-danger";

  const stats = [
    {
      label: "Combined Net Worth",
      val: fmtUsd(combinedNetWorth),
      valClass: "",
      sub:
        netOutsideEquity > 0
          ? `Investable ${fmtUsd(totalInvestable)} + Outside Equity ${fmtUsd(netOutsideEquity)}${totalOutsideDebt > 0 ? ` (${fmtUsd(totalOutsideDebt)} debt)` : ""}`
          : `Investable portfolio (${ov.accounts.length} account(s))`,
    },
  ];

  if (annualSpending > 0) {
    stats.push({
      label: "Implied Withdrawal Rate",
      val: wrTotalPct != null ? `${wrTotalPct.toFixed(2)}%` : "—",
      valClass: wrTone,
      sub:
        (wrCorePct != null && hasLegacyCarve ? `Core ex-Legacy: ${wrCorePct.toFixed(2)}% · ` : "") +
        `Net draw ${fmtUsd(netDraw)}/yr (${fmtUsd(annualSpending)} spend${otherIncome > 0 ? ` − ${fmtUsd(otherIncome)} income` : ""})`,
    });
    stats.push({
      label: "Bond + Cash Runway",
      val: netDraw === 0 ? "Covered" : runwayYears != null ? `${runwayYears.toFixed(1)} yrs` : "—",
      valClass: runwayTone,
      sub: `${fmtUsd(fiCashUsd)} in Fixed Income & Cash (${totalInvestable > 0 ? fmtPct((fiCashUsd / totalInvestable) * 100) : "0.0%"} of investable)`,
    });
  } else {
    const netOutsideCashflow = outsideAssets.reduce((s, a) => s + Number(a.annual_cashflow_usd || 0), 0);
    stats.push({
      label: "Outside / Illiquid Equity",
      val: fmtUsd(netOutsideEquity),
      valClass: "",
      sub: `${outsideAssets.length} outside asset(s)${totalOutsideDebt > 0 ? ` · ${fmtUsd(totalOutsideVal)} gross / ${fmtUsd(totalOutsideDebt)} debt` : " · Paid off"}`,
    });
    stats.push({
      label: "Fixed Income & Cash Buffer",
      val: fmtUsd(fiCashUsd),
      valClass: "",
      sub:
        `${totalInvestable > 0 ? fmtPct((fiCashUsd / totalInvestable) * 100) : "0.0%"} of investable` +
        (netOutsideCashflow !== 0 ? ` · Outside cashflow ${fmtUsd(netOutsideCashflow, true)}/yr` : " · Add target spending in Targets for runway years"),
    });
  }

  const promptSummary =
    `Review my Spending Runway & Balance Sheet: Combined Net Worth ${fmtUsd(combinedNetWorth)} (Investable ${fmtUsd(totalInvestable)}, Outside Equity ${fmtUsd(netOutsideEquity)})` +
    (annualSpending > 0
      ? `, Target Spending ${fmtUsd(annualSpending)}/yr (net draw ${fmtUsd(netDraw)}/yr, Implied WR ${wrTotalPct != null ? `${wrTotalPct.toFixed(2)}%` : "n/a"} total${wrCorePct != null && hasLegacyCarve ? ` / ${wrCorePct.toFixed(2)}% Core` : ""}), Bond + Cash Runway ${runwayYears != null ? `${runwayYears.toFixed(1)} yrs` : "covered"} (${fmtUsd(fiCashUsd)}).`
      : ".") +
    " Stress-test my safe spending rate, liquidity runway, and asset mix.";

  card.append(
    el(
      "div",
      { className: "card-header" },
      el(
        "div",
        {},
        el(
          "div",
          { className: "row-inline" },
          el("h3", { textContent: "Spending Runway & Balance Sheet" }),
          policy.current_age != null ? el("span", { className: "pill num", textContent: `Age ${policy.current_age}` }) : null,
          annualSpending > 0 && otherIncome > 0
            ? el("span", { className: "pill pill-info num", textContent: `Other Income ${fmtUsd(otherIncome)}/yr` })
            : null,
        ),
        el("p", {
          className: "muted",
          style: { fontSize: "0.83rem", marginTop: "0.2rem" },
          textContent: "Outside assets remain excluded from brokerage allocation targets & drift math.",
        }),
      ),
      el(
        "div",
        { className: "row-inline" },
        el("button", {
          type: "button",
          className: "btn btn-sm",
          textContent: "Edit Life Context",
          onClick: () => actions.setActiveTab("targets"),
        }),
        el(
          "button",
          {
            type: "button",
            className: "btn btn-ai btn-sm ask-advisor-link",
            onClick: () => actions.openAdvisorWithPrompt(promptSummary),
          },
          makeRobotIcon(14),
          el("span", { textContent: "Stress-Test" }),
        ),
      ),
    ),
    el(
      "div",
      { className: "grid-3" },
      stats.map((s) =>
        el(
          "div",
          { className: "runway-stat" },
          el("span", { className: "kpi-label", textContent: s.label }),
          el("span", { className: `runway-stat-val num ${s.valClass || ""}`, textContent: s.val }),
          el("span", { className: "kpi-sub", textContent: s.sub }),
        ),
      ),
    ),
  );

  if (outsideAssets.length > 0) {
    card.append(
      el(
        "div",
        { className: "outside-assets-strip" },
        el("span", { className: "muted strong", textContent: "Outside assets:" }),
        ...outsideAssets.map((a, idx) => {
          const eq = Math.max(0, Number(a.estimated_value_usd || 0) - Number(a.debt_usd || 0));
          const cf = a.annual_cashflow_usd != null && Number(a.annual_cashflow_usd) !== 0 ? ` (${fmtUsd(a.annual_cashflow_usd, true)}/yr)` : "";
          return el(
            "span",
            { className: "outside-asset-item num" },
            idx > 0 ? el("span", { className: "muted", "aria-hidden": "true", textContent: "·" }) : null,
            el("strong", { textContent: a.name }),
            el("span", { className: "muted", textContent: `${fmtUsd(eq)} equity${cf}` }),
          );
        }),
      ),
    );
  }
}
