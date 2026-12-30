import { preserveViewportState, tbIcon } from "toolbox-ui";
import { fmtExactUsd, fmtUsd, renderCategoryBars, renderCategoryDonut, renderMonthlyTrendChart } from "../../charts.js";
import { downloadExport } from "../api.js";
import { $, formatMonthLabel, llcLabel, scopeLabel } from "../dom.js";
import { actions, controllers, state } from "../state.js";

// ── Topbar & Timeframe Sync ───────────────────────────────────────────────────

export function syncTimeframeControls() {
  const ov = state.overview;
  if (!ov) return;
  const years = ov.available_years || [];
  const months = ov.available_months || [];

  const yearSel = $("year-select");
  yearSel.replaceChildren();
  for (const y of years) {
    const opt = document.createElement("option");
    opt.value = String(y);
    opt.textContent = String(y);
    yearSel.append(opt);
  }
  if (years.length && (!state.year || !years.includes(state.year))) {
    state.year = years[0];
  }
  if (state.year) yearSel.value = String(state.year);
  yearSel.hidden = !(state.timeframe === "full_year" || state.timeframe === "ytd") || !years.length;

  const monthSel = $("month-select");
  monthSel.replaceChildren();
  for (const m of months) {
    const opt = document.createElement("option");
    opt.value = m;
    opt.textContent = m;
    monthSel.append(opt);
  }
  if (months.length && (!state.month || !months.includes(state.month))) {
    state.month = months[0];
  }
  if (state.month) monthSel.value = state.month;
  monthSel.hidden = state.timeframe !== "month" || !months.length;

  const isCustom = state.timeframe === "custom";
  const fromIn = $("custom-from-input");
  const toIn = $("custom-to-input");
  if (fromIn) {
    fromIn.hidden = !isCustom;
    if (isCustom && !fromIn.value && ov.date_from) fromIn.value = ov.date_from;
  }
  if (toIn) {
    toIn.hidden = !isCustom;
    if (isCustom && !toIn.value && ov.date_to) toIn.value = ov.date_to;
  }
  const tfSel = $("timeframe-select");
  if (tfSel && tfSel.value !== state.timeframe) tfSel.value = state.timeframe;

  $("sample-banner").hidden = !ov.is_sample_data;

  const scopeTitle = state.scope === "combined" ? `Combined (Personal + ${llcLabel()})` : scopeLabel(state.scope);
  const winCap = $("overview-window-caption");
  if (winCap) {
    winCap.textContent = `${scopeTitle} · ${ov.timeframe_label} (${ov.date_from || "—"} to ${ov.date_to || "—"})`;
  }
  const printMeta = $("print-summary-meta");
  if (printMeta) {
    printMeta.textContent = `${scopeTitle} · ${ov.timeframe_label} (${ov.date_from || "—"} to ${ov.date_to || "—"}) · Printed ${new Date().toLocaleDateString("en-US")}`;
  }

  const triageTotal = Math.max(Number(ov.triage?.total_count || 0), state.swarmSuggestions.length);
  const badge = $("badge-triage");
  if (badge) {
    const sp = badge.querySelector("span") || badge;
    sp.textContent = String(triageTotal);
    badge.hidden = triageTotal === 0;
  }
}

export function renderOverviewLoadingSkeleton() {
  const kpiGrid = $("overview-kpis");
  if (!kpiGrid || state.overview) return;
  kpiGrid.setAttribute("aria-busy", "true");
  kpiGrid.replaceChildren();
  for (let i = 0; i < 4; i += 1) {
    const card = document.createElement("div");
    card.className = "kpi-card kpi-skeleton-card";
    const s1 = document.createElement("div");
    s1.className = "tb-skeleton kpi-skel-label";
    const s2 = document.createElement("div");
    s2.className = "tb-skeleton kpi-skel-val";
    const s3 = document.createElement("div");
    s3.className = "tb-skeleton kpi-skel-sub";
    card.append(s1, s2, s3);
    kpiGrid.append(card);
  }
}

// ── Tab 1: Overview ───────────────────────────────────────────────────────────

export function renderOverview() {
  preserveViewportState($("workspace-main"), _renderOverviewBody);
}

function _renderOverviewBody() {
  const ov = state.overview;
  if (!ov) return;
  const hasData = (ov.total_all_transactions || 0) > 0;
  $("empty-onboarding-card").hidden = hasData;

  const k = ov.kpis || {};
  const kpiGrid = $("overview-kpis");
  kpiGrid.removeAttribute("aria-busy");
  kpiGrid.replaceChildren();

  const lbl = llcLabel();
  const cards = [
    {
      label: "Baseline Spend",
      value: fmtUsd(k.baseline_spend_usd),
      sub: `${fmtUsd(k.monthly_baseline_avg_usd)}/mo · ${fmtUsd(k.annualized_baseline_usd)}/yr annualized`,
    },
    {
      label: "Total Spend (incl. One-offs)",
      value: fmtUsd(k.total_spend_usd),
      sub: k.one_off_spend_usd > 0
        ? `Includes ${fmtUsd(k.one_off_spend_usd)} flagged one-offs`
        : "No one-offs flagged in window",
    },
    {
      label: (k.tax_refunds_usd || 0) > 0 ? "Taxes Paid (Net)" : "Taxes Paid (Separate)",
      value: fmtUsd(k.taxes_usd),
      sub: (k.tax_refunds_usd || 0) > 0
        ? `Paid ${fmtUsd(k.taxes_paid_gross_usd)} · Refunds ${fmtUsd(k.tax_refunds_usd)}`
        : "Federal/state taxes excluded from living spend",
    },
    {
      label: "Net Brokerage Draw",
      value: fmtUsd(k.net_schwab_draw_usd, true),
      sub: (() => {
        if ((k.schwab_draws_llc_usd || 0) > 0) {
          const parts = [
            `Personal ${fmtUsd(k.schwab_draws_personal_usd || 0)}`,
            `${lbl} ${fmtUsd(k.schwab_draws_llc_usd || 0)}`,
          ];
          if ((k.schwab_contributions_usd || 0) > 0) {
            parts.push(`Back ${fmtUsd(k.schwab_contributions_usd)}`);
          }
          return parts.join(" · ");
        }
        return `From brokerage ${fmtUsd(k.schwab_draws_usd)} · Back ${fmtUsd(k.schwab_contributions_usd)}`;
      })(),
    },
    {
      label: `Net ${lbl} Funding`,
      value: fmtUsd(k.net_llc_funding_usd, true),
      sub: (() => {
        const parts = [];
        if ((k.llc_from_brokerage_usd || 0) !== 0) {
          parts.push(`Brokerage ${fmtUsd(k.llc_from_brokerage_usd)}`);
        }
        if ((k.llc_from_personal_usd || 0) !== 0) {
          parts.push(`Personal ${fmtUsd(k.llc_from_personal_usd)}`);
        }
        return parts.length ? parts.join(" · ") : `Brokerage & Personal transfers into ${lbl}`;
      })(),
    },
  ];

  for (const c of cards) {
    const el = document.createElement("div");
    el.className = "kpi-card";
    const cardLabel = document.createElement("div");
    cardLabel.className = "kpi-label";
    cardLabel.textContent = c.label;
    const val = document.createElement("div");
    val.className = "kpi-val num";
    val.textContent = c.value;
    const sub = document.createElement("div");
    sub.className = "kpi-sub";
    sub.textContent = c.sub;
    el.append(cardLabel, val, sub);
    kpiGrid.append(el);
  }

  // Personal vs LLC side-by-side split card (when viewing Combined and there is data)
  const splitCard = $("entity-split-card");
  const showSplit = hasData && state.scope === "combined";
  splitCard.hidden = !showSplit;
  if (showSplit) {
    const sp = ov.entity_split || {};
    const grid = $("entity-split-grid");
    grid.replaceChildren();
    for (const [key, title, badgeClass] of [
      ["personal", "Personal Living", "pill-accent"],
      ["llc", lbl, "pill-llc"],
    ]) {
      const d = sp[key] || {};
      const box = document.createElement("div");
      box.className = "split-box";
      const head = document.createElement("div");
      head.className = "row-between";
      const h3 = document.createElement("strong");
      h3.textContent = title;
      const badge = document.createElement("span");
      badge.className = `pill ${badgeClass} num`;
      badge.textContent = `${fmtUsd(d.total_usd || 0)} Total`;
      head.append(h3, badge);

      const line1 = document.createElement("div");
      line1.className = "muted num";
      line1.style.fontSize = "0.85rem";
      const ann = ov.active_months ? (Number(d.baseline_usd || 0) / ov.active_months) * 12 : 0;
      line1.textContent = `Baseline: ${fmtUsd(d.baseline_usd || 0)} (~${fmtUsd(ann)}/yr) · One-offs: ${fmtUsd(d.one_off_usd || 0)}`;

      const line2 = document.createElement("div");
      line2.className = "muted num";
      line2.style.fontSize = "0.82rem";
      line2.textContent = `Taxes: ${fmtUsd(d.tax_usd || 0)} · Income: ${fmtUsd(d.income_usd || 0)}`;

      box.append(head, line1, line2);
      grid.append(box);
    }
  }

  renderPortfolioRunwayStrip();

  const onSelectCategory = (catId) => {
    state.txFilters.category_id = catId;
    controllers.txCategoryFilterPicker?.setValue(catId);
    actions.switchTab("transactions");
    actions.refreshTransactions();
  };
  renderCategoryBars($("category-bars-container"), ov.categories || [], onSelectCategory, lbl);
  renderCategoryDonut(
    $("category-donut-container"),
    ov.categories || [],
    Number(k.total_spend_usd || 0),
    onSelectCategory,
    lbl,
  );
  renderMonthlyTrendSection();
  renderTopMerchants(ov, lbl);
  renderRecurringCharges(ov, lbl);
}

export function renderPortfolioRunwayStrip() {
  const strip = $("portfolio-runway-strip");
  const grid = $("portfolio-runway-grid");
  if (!strip || !grid) return;

  const p = state.portfolio;
  const ov = state.overview;
  const hasData = (ov?.total_all_transactions || 0) > 0;
  const totInv = Number(p?.total_investable_usd || 0);
  if (!p?.found || !hasData || totInv <= 0) {
    strip.hidden = true;
    grid.replaceChildren();
    return;
  }

  strip.hidden = false;
  const coreInv = Number(p.core_investable_usd || totInv);
  const fiCash = Number(p.fixed_income_and_cash_usd || 0);
  const life = p.life_context || {};
  const otherInc = Number(life.other_annual_income_usd || 0);
  const targetSpend = Number(life.annual_spending_usd || 0);

  const activeM = Math.max(1, Number(ov.active_months || 1));
  const pSplit = ov.entity_split?.personal || {};
  const lSplit = ov.entity_split?.llc || {};
  const k = ov.kpis || {};
  const lbl = llcLabel();

  const annPersonalBase = (Number(pSplit.baseline_usd || 0) / activeM) * 12;
  const annLlcTotal = (Number(lSplit.total_usd || 0) / activeM) * 12;
  const annCombinedBase = annPersonalBase + annLlcTotal;
  const annActiveBase = Number(k.annualized_baseline_usd || 0);
  const annActiveTotal = Number(k.annualized_total_usd || 0);

  // Active view withdrawal rate & runway (mirrors app/prompts.py:131-166)
  const netDrawActive = Math.max(0, annActiveBase - otherInc);
  const netDrawExLlc = Math.max(0, annPersonalBase - otherInc);
  const netDrawWithLlc = Math.max(0, annCombinedBase - otherInc);

  const wrActiveTot = (netDrawActive / totInv) * 100;
  const wrActiveCore = coreInv > 0 ? (netDrawActive / coreInv) * 100 : 0;
  const wrExLlcTot = (netDrawExLlc / totInv) * 100;
  const wrWithLlcTot = (netDrawWithLlc / totInv) * 100;

  const runwayActiveYrs = (netDrawActive > 0 && fiCash > 0) ? (fiCash / netDrawActive) : null;
  const runwayExLlcYrs = (netDrawExLlc > 0 && fiCash > 0) ? (fiCash / netDrawExLlc) : null;

  const metaEl = $("portfolio-runway-meta");
  if (metaEl) {
    metaEl.textContent = `${fmtUsd(totInv)} Investable · As of ${p.as_of_date || "Latest"}`;
  }
  const samplePill = $("portfolio-runway-sample-pill");
  if (samplePill) samplePill.hidden = !p.is_sample_portfolio;

  const showLlcDelta = state.scope === "combined" && annLlcTotal > 0;
  const wrTone = wrActiveTot > 5.0 ? "text-danger" : (wrActiveTot > 4.0 ? "text-warm" : "text-ok");

  const stats = [
    {
      label: showLlcDelta
        ? `Implied Withdrawal Rate (incl. ${lbl})`
        : `Implied Withdrawal Rate (${scopeLabel(state.scope)})`,
      value: `${wrActiveTot.toFixed(2)}%`,
      valClass: wrTone,
      sub: (() => {
        const parts = [`${wrActiveCore.toFixed(2)}% of Core`];
        if (showLlcDelta) {
          parts.push(`ex-${lbl}: ${wrExLlcTot.toFixed(2)}%`);
        } else if (state.scope === "personal" && annLlcTotal > 0) {
          parts.push(`w/ ${lbl}: ${wrWithLlcTot.toFixed(2)}%`);
        }
        if (otherInc > 0) parts.push(`net of ${fmtUsd(otherInc)}/yr income`);
        return parts.join(" · ");
      })(),
    },
    {
      label: "FI + Cash Runway",
      value: runwayActiveYrs !== null
        ? `${runwayActiveYrs.toFixed(1)} yrs`
        : (netDrawActive <= 0 ? "Covered" : "—"),
      valClass: runwayActiveYrs !== null && runwayActiveYrs >= 5 ? "text-ok" : "",
      sub: (() => {
        const parts = [`${fmtUsd(fiCash)} FI + cash sleeve`];
        if (showLlcDelta && runwayExLlcYrs !== null) {
          parts.push(`ex-${lbl}: ${runwayExLlcYrs.toFixed(1)} yrs`);
        }
        return parts.join(" · ");
      })(),
    },
  ];

  if (targetSpend > 0) {
    const diff = annActiveBase - targetSpend;
    const diffPct = (diff / targetSpend) * 100;
    const over = diff > 0;
    const sign = over ? "+" : "";
    stats.push({
      label: "vs. Portfolio Target Spend",
      value: `${fmtUsd(diff, true)}/yr`,
      valueNote: `(${sign}${diffPct.toFixed(1)}%)`,
      valClass: over ? (diffPct >= 10 ? "text-warm" : "") : "text-ok",
      sub: (() => {
        const parts = [`Pace ${fmtUsd(annActiveBase)}/yr vs ${fmtUsd(targetSpend)}/yr target`];
        if (Number(k.one_off_spend_usd || 0) > 0) {
          parts.push(`${fmtUsd(annActiveTotal)}/yr w/ one-offs`);
        }
        return parts.join(" · ");
      })(),
    });
  } else {
    stats.push({
      label: "Annualized Net Draw",
      value: `${fmtUsd(netDrawActive)}/yr`,
      valClass: "",
      sub: Number(k.one_off_spend_usd || 0) > 0
        ? `Baseline pace (${fmtUsd(annActiveTotal)}/yr incl. one-offs)`
        : `Annualized from ${ov.timeframe_label}`,
    });
  }

  grid.replaceChildren();
  for (const s of stats) {
    const box = document.createElement("div");
    box.className = "runway-stat";
    const lab = document.createElement("div");
    lab.className = "runway-label";
    lab.textContent = s.label;
    const val = document.createElement("div");
    val.className = `runway-val num${s.valClass ? ` ${s.valClass}` : ""}`;
    val.textContent = s.value;
    if (s.valueNote) {
      const noteSpan = document.createElement("span");
      noteSpan.className = "runway-pct";
      noteSpan.textContent = ` ${s.valueNote}`;
      val.append(noteSpan);
    }
    const sub = document.createElement("div");
    sub.className = "runway-sub num";
    sub.textContent = s.sub;
    box.append(lab, val, sub);
    grid.append(box);
  }
}

export function renderTopMerchants(ov, lbl) {
  const list = $("top-merchants-list");
  const cap = $("top-merchants-caption");
  if (!list) return;
  list.replaceChildren();

  const items = ov?.top_merchants || [];
  if (cap) {
    cap.textContent = items.length
      ? `Top ${items.length} merchants in ${ov.timeframe_label} · Click any row for YTD & full history`
      : "Highest spend in active window · Click any merchant for full history";
  }

  if (!items.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No merchant spending in this timeframe yet.";
    list.append(p);
    return;
  }

  for (const m of items.slice(0, 12)) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "merchant-row";
    btn.title = `Inspect all transactions for ${m.merchant_name}`;
    btn.addEventListener("click", () => {
      actions.openMerchantDrilldown({
        merchant_key: m.merchant_key,
        merchant_name: m.merchant_name,
        entity_scope: m.entity_scope,
      });
    });

    const main = document.createElement("div");
    main.className = "merchant-row-main";
    const titleRow = document.createElement("div");
    titleRow.className = "merchant-row-title";
    const nameEl = document.createElement("strong");
    nameEl.textContent = m.merchant_name || m.merchant_key;
    titleRow.append(nameEl);
    if (m.entity_scope === "llc") {
      const tag = document.createElement("span");
      tag.className = "pill pill-llc";
      tag.textContent = lbl;
      titleRow.append(tag);
    }

    const avgUsd = m.tx_count > 0 ? Number(m.total_usd || 0) / m.tx_count : 0;
    const sub = document.createElement("div");
    sub.className = "merchant-row-sub num";
    sub.textContent = `${m.category_name || "Uncategorized"} · ${m.tx_count} charge${m.tx_count === 1 ? "" : "s"} · avg ${fmtUsd(avgUsd)}`;
    main.append(titleRow, sub);

    const right = document.createElement("div");
    right.className = "merchant-row-right num";
    const amt = document.createElement("div");
    amt.className = "merchant-row-amt";
    amt.textContent = fmtUsd(m.total_usd);
    right.append(amt);

    btn.append(main, right);
    list.append(btn);
  }
}

export function renderRecurringCharges(ov, lbl) {
  const list = $("recurring-charges-list");
  const pill = $("recurring-summary-pill");
  const cap = $("recurring-caption");
  if (!list) return;
  list.replaceChildren();

  const rec = ov?.recurring || { items: [], count: 0, monthly_run_rate_usd: 0, annual_run_rate_usd: 0, price_creep_count: 0 };
  const items = rec.items || [];

  if (pill) {
    if (items.length > 0) {
      pill.hidden = false;
      pill.textContent = `${fmtUsd(rec.monthly_run_rate_usd)}/mo · ${fmtUsd(rec.annual_run_rate_usd)}/yr`;
    } else {
      pill.hidden = true;
    }
  }
  if (cap) {
    const creepPart = rec.price_creep_count > 0
      ? ` · ${rec.price_creep_count} price hike${rec.price_creep_count === 1 ? "" : "s"} detected`
      : "";
    cap.textContent = items.length
      ? `${rec.count} recurring bill${rec.count === 1 ? "" : "s"} detected from cadence${creepPart} · Click to drill in`
      : "Monthly, quarterly, and annual charges appear automatically once 2+ cycles are imported.";
  }

  if (!items.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No recurring subscriptions or fixed bills detected yet.";
    list.append(p);
    return;
  }

  const cadenceLabels = {
    monthly: ["Monthly", "mo"],
    quarterly: ["Quarterly", "qtr"],
    annual: ["Annual", "yr"],
  };

  for (const item of items.slice(0, 15)) {
    const [cadLabel, cadUnit] = cadenceLabels[item.cadence] || ["Recurring", "mo"];
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "merchant-row recurring-row";
    btn.title = `Inspect recurring history for ${item.merchant_name}`;
    btn.addEventListener("click", () => {
      actions.openMerchantDrilldown({
        merchant_key: item.merchant_key,
        merchant_name: item.merchant_name,
        entity_scope: item.entity_scope,
        category_id: item.category_id,
      });
    });

    const main = document.createElement("div");
    main.className = "merchant-row-main";

    const titleRow = document.createElement("div");
    titleRow.className = "merchant-row-title";
    const nameEl = document.createElement("strong");
    nameEl.textContent = item.merchant_name || item.merchant_key;
    const cadPill = document.createElement("span");
    cadPill.className = "pill";
    cadPill.textContent = cadLabel;
    titleRow.append(nameEl, cadPill);
    if (item.entity_scope === "llc") {
      const tag = document.createElement("span");
      tag.className = "pill pill-llc";
      tag.textContent = lbl;
      titleRow.append(tag);
    }
    if (item.price_creep) {
      const creep = document.createElement("span");
      creep.className = "pill pill-warm num";
      creep.textContent = `+${fmtUsd(item.price_creep_monthly_usd)}/mo`;
      creep.title = `Latest ${fmtExactUsd(item.latest_amount_usd)} vs prior median ${fmtExactUsd(item.median_amount_usd)} (+${Number(item.delta_pct || 0).toFixed(0)}%)`;
      titleRow.append(creep);
    }

    const sub = document.createElement("div");
    sub.className = "merchant-row-sub num";
    sub.textContent = `${item.category_name || "Uncategorized"} · Next est. ${item.next_expected_date} · ${item.occurrences} charges`;
    main.append(titleRow, sub);

    const right = document.createElement("div");
    right.className = "merchant-row-right num";
    const amt = document.createElement("div");
    amt.className = "merchant-row-amt";
    amt.textContent = `${fmtExactUsd(item.latest_amount_usd)}/${cadUnit}`;
    const ann = document.createElement("div");
    ann.className = "merchant-row-meta";
    ann.textContent = `${fmtUsd(item.annual_equivalent_usd)}/yr`;
    right.append(amt, ann);

    btn.append(main, right);
    list.append(btn);
  }
}

export async function jumpToMonthTransactions(ym, categoryId = "") {
  // Keep Overview's global timeframe (e.g. Trailing 12M) intact; apply month locally to Transactions!
  state.txFilters.month = ym;
  state.txFilters.date_from = "";
  state.txFilters.date_to = "";
  if ($("tx-date-from")) $("tx-date-from").value = "";
  if ($("tx-date-to")) $("tx-date-to").value = "";
  state.txFilters.category_id = categoryId;
  controllers.txCategoryFilterPicker?.setValue(categoryId);
  state.txFilters.flow_kind = "expense";
  $("tx-flow-filter").value = "expense";
  state.txSort = { by: "amount", dir: "desc" };
  actions.switchTab("transactions");
  await actions.refreshTransactions();
}

export function renderMonthlyTrendSection() {
  const ov = state.overview;
  if (!ov) return;
  const series = ov.monthly_trend || [];
  const lbl = llcLabel();

  if (state.selectedTrendMonth && !series.some((m) => m.month === state.selectedTrendMonth)) {
    state.selectedTrendMonth = "";
  }

  renderMonthlyTrendChart($("monthly-trend-container"), series, state.trendMode, {
    llcLabel: lbl,
    selectedMonth: state.selectedTrendMonth,
    onSelectMonth: (ym) => {
      state.selectedTrendMonth = state.selectedTrendMonth === ym ? "" : ym;
      renderMonthlyTrendSection();
    },
  });

  const panel = $("monthly-drilldown");
  const entry = series.find((m) => m.month === state.selectedTrendMonth);
  if (!entry) {
    panel.hidden = true;
    panel.replaceChildren();
    return;
  }

  panel.hidden = false;
  panel.replaceChildren();

  const head = document.createElement("div");
  head.className = "month-drilldown-head";

  const left = document.createElement("div");
  const titleRow = document.createElement("div");
  titleRow.className = "row-inline";
  const title = document.createElement("strong");
  title.style.fontSize = "0.96rem";
  title.textContent = `${formatMonthLabel(entry.month)} — Top Categories`;
  const totalPill = document.createElement("span");
  totalPill.className = "pill pill-accent num";
  totalPill.textContent = `${fmtUsd(entry.total_usd)} Spend`;
  titleRow.append(title, totalPill);

  const metaParts = [];
  if (state.scope === "combined") {
    metaParts.push(`Personal ${fmtUsd(entry.personal_usd)}`);
    if (entry.llc_usd > 0) metaParts.push(`${lbl} ${fmtUsd(entry.llc_usd)}`);
  }
  if (entry.one_off_usd > 0) metaParts.push(`One-offs ${fmtUsd(entry.one_off_usd)}`);
  if (entry.tax_usd > 0) metaParts.push(`Taxes ${fmtUsd(entry.tax_usd)}`);
  const meta = document.createElement("div");
  meta.className = "muted num";
  meta.style.fontSize = "0.8rem";
  meta.textContent = `${metaParts.join(" · ")}${metaParts.length ? " · " : ""}Click a category to inspect its rows`;
  left.append(titleRow, meta);

  const drillActions = document.createElement("div");
  drillActions.className = "row-inline";
  const inspectBtn = document.createElement("button");
  inspectBtn.type = "button";
  inspectBtn.className = "btn btn-sm";
  inspectBtn.textContent = `View ${formatMonthLabel(entry.month)} Expenses`;
  inspectBtn.addEventListener("click", () => jumpToMonthTransactions(entry.month));

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn-icon btn-icon-ghost";
  closeBtn.setAttribute("aria-label", "Close monthly category breakdown");
  closeBtn.append(tbIcon("close"));
  closeBtn.addEventListener("click", () => {
    state.selectedTrendMonth = "";
    renderMonthlyTrendSection();
  });

  drillActions.append(inspectBtn, closeBtn);
  head.append(left, drillActions);

  const barsWrap = document.createElement("div");
  renderCategoryBars(
    barsWrap,
    entry.top_categories || [],
    (catId) => jumpToMonthTransactions(entry.month, catId),
    lbl,
  );

  panel.append(head, barsWrap);
}

export function wireOverviewEvents() {
  $("portfolio-runway-ask-btn")?.addEventListener("click", () => {
    actions.openAdvisorWithPrefill(
      `Using my live Portfolio Planner net worth and fixed-income runway, compare my implied withdrawal rate and runway WITH vs. WITHOUT ${llcLabel()} spend.`,
    );
  });

  $("overview-export-tax-btn").addEventListener("click", () => downloadExport("tax_csv"));
  $("overview-print-btn").addEventListener("click", () => {
    if (state.activeTab !== "overview") {
      actions.switchTab("overview", { updateHash: false });
    }
    window.requestAnimationFrame(() => window.print());
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-trend-mode]")).forEach((btn) => {
    btn.addEventListener("click", () => {
      state.trendMode = btn.dataset.trendMode;
      document.querySelectorAll("[data-trend-mode]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
      renderMonthlyTrendSection();
    });
  });
}
