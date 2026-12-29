/* Overview dashboard rendering: KPIs, Legacy sleeve, Allocation, Guardrails, Runway, and Sectors. */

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
import {
  renderFixedIncomeCard,
  renderTaxBucketSection,
  renderTaxOpportunitiesCard,
} from "./tax_income.js";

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

  const kpiCards = [
    {
      label: hasLegacy ? "Total Investable Net Worth" : ov.pricing_mode === "live" ? "Estimated Live Value" : "Statement Value",
      val: fmtUsd(ov.total_value_usd),
      sub:
        (hasLegacy
          ? `Core ${fmtUsd(ov.core_value_usd)} · Legacy ${fmtUsd(ov.legacy_value_usd)} (${fmtPct(ov.legacy_pct_of_total)})`
          : ov.pricing_mode === "live"
            ? `${fmtUsd(ov.live_delta_usd, true)} vs statements (${ov.live_priced_count}/${ov.total_quoted_eligible} live)`
            : `${ov.accounts.length} account(s) · ${ov.holdings.length} holding(s)`) + outsideNote,
    },
    {
      label: hasLegacy && ov.legacy_handling_mode === "carve_out" ? "Core Drift Status" : "Drift Status",
      val: ov.drift_count > 0 ? `${ov.drift_count} Out of Band` : "On Target",
      valClass: ov.drift_count > 0 ? "text-warm" : "text-ok",
      sub: `Band: ±${ov.policy.drift_abs_threshold_pct}% abs / ±${ov.policy.drift_rel_threshold_pct}% rel`,
    },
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
                ? "Carved out from Core rebalance targets & flyer caps. Never auto-sold — preferred for DAF gifting & planned cash attrition."
                : "Included in Total targets (Count & Dilute mode), locked from auto-sells — preferred for DAF gifting & planned cash attrition.",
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

  renderTimelineChart($("overview-timeline"), ov.timeline);

  // Sectors table (show both Core % and Total incl. Legacy % when Legacy is carved out)
  const secBox = $("overview-sectors");
  secBox.replaceChildren();
  const totalSecMap = new Map((ov.total_sector_exposure || []).map((s) => [s.sector, s]));
  const secRows = hasLegacy && ov.legacy_handling_mode === "carve_out" ? (ov.total_sector_exposure || []) : (ov.sector_exposure || []);
  const coreSecMap = new Map((ov.sector_exposure || []).map((s) => [s.sector, s]));
  if (!secRows.length) {
    secBox.append(el("p", { className: "muted", textContent: "Refresh prices/analytics or classify holdings to view look-through sector weights." }));
  } else {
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
    const tbl = el(
      "div",
      { className: "table-wrapper compact-table", tabIndex: 0, role: "region", "aria-label": "Look-through sector exposure" },
      el(
        "table",
        {},
        el(
          "thead",
          {},
          el(
            "tr",
            {},
            el("th", { textContent: "Sector" }),
            el("th", { className: "num", textContent: "Total $" }),
            showBoth ? el("th", { className: "num", textContent: "Core %" }) : null,
            el("th", { className: "num", textContent: showBoth ? "Total %" : "Weight" }),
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
              el("td", { textContent: s.sector }),
              el("td", { className: "num", textContent: fmtUsd(tRow.value_usd) }),
              showBoth ? el("td", { className: "num muted", textContent: cRow ? fmtPct(cRow.pct) : "0.0%" }) : null,
              el("td", { className: "num strong", textContent: fmtPct(tRow.pct) }),
            );
          }),
        ),
      ),
    );
    secBox.append(tbl);
  }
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
        (netOutsideCashflow !== 0 ? ` · Outside cashflow ${fmtUsd(netOutsideCashflow, true)}/yr` : " · Add target spending in Targets & Policy for runway years"),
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
