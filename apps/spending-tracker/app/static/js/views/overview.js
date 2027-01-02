import { preserveViewportState, printSection, rafThrottle, tbIcon } from "toolbox-ui";
import {
  fmtExactUsd,
  fmtUsd,
  renderCategoryBars,
  renderCategoryDonut,
  renderColumnarLedgerSheet,
  renderMonthlyTrendChart,
} from "../../charts.js";
import { downloadExport, resolveActiveTaxYear } from "../api.js";
import { $, formatMonthLabel, llcLabel, scopeLabel } from "../dom.js";
import { actions, controllers, persistViewState, state } from "../state.js";

const SUPPORTS_POPOVER =
  typeof HTMLElement !== "undefined" && Object.hasOwn(HTMLElement.prototype, "popover");

const TAX_JURISDICTION_LABELS = {
  federal: "Federal",
  ca: "CA",
  ny: "NY",
  nyc: "NYC",
  property: "Property",
  other: "Other",
};

const TAX_TYPE_LABELS = {
  estimated_q1: "Q1",
  estimated_q2: "Q2",
  estimated_q3: "Q3",
  estimated_q4: "Q4",
  extension: "Ext",
  balance_due: "Balance",
  refund: "Refund",
};

// ── Topbar & Timeframe Sync ───────────────────────────────────────────────────

export function syncTimeframeControls() {
  const ov = state.overview;
  if (!ov) return;
  const years = [...(ov.available_years || [])];
  if (
    state.year &&
    (state.timeframe === "full_year" || state.timeframe === "ytd") &&
    !years.includes(state.year)
  ) {
    years.push(state.year);
    years.sort((a, b) => b - a);
  }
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

  $("sample-banner").hidden = !ov.is_sample_data || Boolean(state.user?.is_sample_workspace);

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
  const taxSchedule = ov.tax_schedule || null;
  const activeTaxYear = Number(taxSchedule?.tax_year || resolveActiveTaxYear());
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
      kind: "tax",
      label: (k.tax_refunds_usd || 0) > 0 ? "Taxes Paid (Net)" : "Taxes Paid (Separate)",
      value: fmtUsd(k.taxes_usd),
      sub: (k.tax_refunds_usd || 0) > 0
        ? `Paid ${fmtUsd(k.taxes_paid_gross_usd)} · Refunds ${fmtUsd(k.tax_refunds_usd)}`
        : "Federal/state taxes excluded from living spend",
    },
    {
      label: state.scope === "combined" ? "Net Brokerage Draw" : `Net Brokerage Draw (${scopeLabel(state.scope)})`,
      value: fmtUsd(k.net_schwab_draw_usd, true),
      sub: (() => {
        if (state.scope === "combined" && (k.schwab_draws_llc_usd || 0) > 0) {
          const parts = [
            `Personal ${fmtUsd(k.schwab_draws_personal_usd || 0)}`,
            `${lbl} ${fmtUsd(k.schwab_draws_llc_usd || 0)}`,
          ];
          if ((k.schwab_contributions_usd || 0) > 0) {
            parts.push(`Back ${fmtUsd(k.schwab_contributions_usd)}`);
          }
          return parts.join(" · ");
        }
        if (state.scope === "llc") {
          return `Direct to ${lbl} ${fmtUsd(k.schwab_draws_usd)} · Back ${fmtUsd(k.schwab_contributions_usd)}`;
        }
        return `From brokerage ${fmtUsd(k.schwab_draws_usd)} · Back ${fmtUsd(k.schwab_contributions_usd)}`;
      })(),
    },
  ];
  if (state.scope !== "personal") {
    cards.push({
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
    });
  }

  for (const c of cards) {
    const el = document.createElement("div");
    el.className = c.kind === "tax" ? "kpi-card kpi-card-tax" : "kpi-card";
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

    if (c.kind === "tax") {
      const actRow = document.createElement("div");
      actRow.className = "kpi-tax-actions no-print";

      const schedBtn = document.createElement("button");
      schedBtn.type = "button";
      schedBtn.id = "tax-schedule-trigger";
      schedBtn.className = "btn btn-sm kpi-tax-trigger";
      schedBtn.setAttribute("popovertarget", "tax-schedule-popover");
      schedBtn.setAttribute("aria-controls", "tax-schedule-popover");
      const schedLbl = document.createElement("span");
      schedLbl.textContent = `${activeTaxYear} Schedule`;
      schedBtn.append(schedLbl, tbIcon("chevron-down", "sm"));
      if (!SUPPORTS_POPOVER) {
        schedBtn.addEventListener("click", () => {
          const pop = $("tax-schedule-popover");
          if (pop) pop.classList.toggle(":popover-open");
        });
      }

      const csvBtn = document.createElement("button");
      csvBtn.type = "button";
      csvBtn.id = "tax-csv-export-btn";
      csvBtn.className = "btn btn-ghost btn-sm kpi-tax-csv-btn";
      csvBtn.title = `Export ${activeTaxYear} tax summary CSV`;
      const csvLbl = document.createElement("span");
      csvLbl.textContent = "Tax CSV";
      csvBtn.append(tbIcon("download", "sm"), csvLbl);
      csvBtn.addEventListener("click", () => {
        downloadExport("tax_csv", { year: activeTaxYear });
      });

      actRow.append(schedBtn, csvBtn);
      el.append(actRow);
    }

    kpiGrid.append(el);
  }

  renderTaxSchedulePopover(ov, activeTaxYear);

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

export function closeTaxSchedulePopover() {
  const pop = $("tax-schedule-popover");
  if (!pop) return;
  if (SUPPORTS_POPOVER) {
    try {
      if (pop.matches(":popover-open")) pop.hidePopover();
    } catch {
      // ignore if disconnected
    }
  }
  pop.classList.remove(":popover-open");
}

export function renderTaxSchedulePopover(ov, fallbackYear = resolveActiveTaxYear()) {
  const pop = $("tax-schedule-popover");
  if (!pop) return;
  pop.replaceChildren();

  const sched = ov?.tax_schedule || null;
  const yr = Number(sched?.tax_year || fallbackYear);
  const quarters = Array.isArray(sched?.quarters)
    ? sched.quarters
    : [
        { key: "estimated_q1", label: "Q1", due_hint: "Apr 15", federal_usd: 0, state_usd: 0, total_usd: 0, count: 0 },
        { key: "estimated_q2", label: "Q2", due_hint: "Jun 15", federal_usd: 0, state_usd: 0, total_usd: 0, count: 0 },
        { key: "estimated_q3", label: "Q3", due_hint: "Sep 15", federal_usd: 0, state_usd: 0, total_usd: 0, count: 0 },
        { key: "estimated_q4", label: "Q4", due_hint: "Jan 15", federal_usd: 0, state_usd: 0, total_usd: 0, count: 0 },
      ];
  const other = sched?.other_buckets || {};
  const payments = Array.isArray(sched?.payments) ? sched.payments : [];
  const netUsd = Number(sched?.net_usd || 0);

  const head = document.createElement("div");
  head.className = "tax-sched-head";
  const headLeft = document.createElement("div");
  headLeft.className = "row-inline";
  const title = document.createElement("h3");
  title.id = "tax-schedule-title";
  title.className = "tax-sched-title";
  title.textContent = state.scope === "combined"
    ? `Tax Year ${yr} Schedule`
    : `Tax Year ${yr} Schedule (${scopeLabel(state.scope)})`;
  const netPill = document.createElement("span");
  netPill.className = "pill pill-accent num";
  netPill.textContent = `${fmtUsd(netUsd)} Net`;
  headLeft.append(title, netPill);

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn-icon btn-icon-ghost";
  closeBtn.setAttribute("popovertarget", "tax-schedule-popover");
  closeBtn.setAttribute("popovertargetaction", "hide");
  closeBtn.setAttribute("aria-label", "Close tax payment schedule");
  closeBtn.append(tbIcon("close"));
  if (!SUPPORTS_POPOVER) {
    closeBtn.addEventListener("click", closeTaxSchedulePopover);
  }
  head.append(headLeft, closeBtn);
  pop.append(head);

  const table = document.createElement("table");
  table.className = "tax-sched-table";

  const thead = document.createElement("thead");
  const htr = document.createElement("tr");
  for (const col of [
    { label: "Period", isNum: false },
    { label: "Federal", isNum: true },
    { label: "State", isNum: true },
    { label: "Total", isNum: true },
  ]) {
    const th = document.createElement("th");
    th.scope = "col";
    if (col.isNum) th.className = "num";
    th.textContent = col.label;
    htr.append(th);
  }
  thead.append(htr);
  table.append(thead);

  const tbody = document.createElement("tbody");
  const fmtCell = (n) => (Math.abs(Number(n || 0)) >= 0.005 ? fmtUsd(n) : "—");
  for (const q of quarters) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.scope = "row";
    const qName = document.createElement("strong");
    qName.textContent = q.label;
    const due = document.createElement("span");
    due.className = "muted tax-sched-due";
    due.textContent = ` · ${q.due_hint}`;
    th.append(qName, due);

    const tdFed = document.createElement("td");
    tdFed.className = "num";
    tdFed.textContent = fmtCell(q.federal_usd);

    const tdState = document.createElement("td");
    tdState.className = "num";
    tdState.textContent = fmtCell(q.state_usd);

    const tdTot = document.createElement("td");
    tdTot.className = "num strong";
    tdTot.textContent = fmtCell(q.total_usd);

    tr.append(th, tdFed, tdState, tdTot);
    tbody.append(tr);
  }

  const addExtraRow = (label, amount, { isRefund = false } = {}) => {
    if (Math.abs(Number(amount || 0)) < 0.005) return;
    const tr = document.createElement("tr");
    tr.className = "tax-sched-extra-row";
    const th = document.createElement("th");
    th.scope = "row";
    th.colSpan = 3;
    th.textContent = label;
    const td = document.createElement("td");
    td.className = `num strong${isRefund ? " text-ok" : ""}`;
    td.textContent = isRefund ? `-${fmtUsd(amount)}` : fmtUsd(amount);
    tr.append(th, td);
    tbody.append(tr);
  };
  addExtraRow("Property Tax", other.property_usd);
  addExtraRow("Extension Payment", other.extension_usd);
  addExtraRow("Balance Due", other.balance_due_usd);
  addExtraRow("Tax Refunds", other.refund_usd, { isRefund: true });
  table.append(tbody);

  const tfoot = document.createElement("tfoot");
  const ftr = document.createElement("tr");
  const fth = document.createElement("th");
  fth.scope = "row";
  fth.colSpan = 3;
  fth.textContent = `Net ${yr} Tax Outflow`;
  const ftd = document.createElement("td");
  ftd.className = "num strong";
  ftd.textContent = fmtExactUsd(netUsd);
  ftr.append(fth, ftd);
  tfoot.append(ftr);
  table.append(tfoot);
  pop.append(table);

  if (payments.length > 0) {
    const payWrap = document.createElement("div");
    payWrap.className = "tax-sched-payments";
    for (const p of payments) {
      const row = document.createElement("div");
      row.className = "tax-sched-pay-row";

      const left = document.createElement("div");
      left.className = "tax-sched-pay-main";
      const top = document.createElement("div");
      top.className = "row-inline";
      const dt = document.createElement("span");
      dt.className = "muted num tax-sched-pay-date";
      dt.textContent = p.tx_date;
      const jur = document.createElement("span");
      jur.className = "pill";
      jur.textContent = TAX_JURISDICTION_LABELS[p.jurisdiction] || "Tax";
      const typ = document.createElement("span");
      typ.className = `pill ${p.kind === "refund" ? "pill-ok" : ""}`;
      typ.textContent = TAX_TYPE_LABELS[p.inferred_payment_type] || "Payment";
      top.append(dt, jur, typ);

      const merch = document.createElement("div");
      merch.className = "tax-sched-pay-merch";
      merch.textContent = p.merchant_name || "Tax payment";
      left.append(top, merch);

      const amt = document.createElement("span");
      amt.className = `num strong ${p.kind === "refund" ? "text-ok" : ""}`;
      amt.textContent = p.kind === "refund"
        ? `+${fmtExactUsd(p.amount_usd)}`
        : fmtExactUsd(p.amount_usd);

      row.append(left, amt);
      payWrap.append(row);
    }
    pop.append(payWrap);
  } else {
    const empty = document.createElement("p");
    empty.className = "muted tax-sched-empty";
    empty.textContent = `No tax payments recorded for ${yr}.`;
    pop.append(empty);
  }

  const foot = document.createElement("div");
  foot.className = "tax-sched-foot";

  const viewBtn = document.createElement("button");
  viewBtn.type = "button";
  viewBtn.className = "btn btn-sm";
  const viewLbl = document.createElement("span");
  viewLbl.textContent = "View Tax Rows";
  viewBtn.append(viewLbl, tbIcon("arrow-right", "sm"));
  viewBtn.addEventListener("click", async () => {
    closeTaxSchedulePopover();
    state.timeframe = "full_year";
    state.year = yr;
    state.txFilters.month = "";
    state.txFilters.flow_kind = "tax";
    if ($("tx-flow-filter")) $("tx-flow-filter").value = "tax";
    state.txFilters.category_id = "";
    controllers.txCategoryFilterPicker?.setValue("");
    persistViewState({ replace: true });
    actions.switchTab("transactions");
    await actions.refreshAll();
  });

  const exportBtn = document.createElement("button");
  exportBtn.type = "button";
  exportBtn.className = "btn btn-primary btn-sm";
  const expLbl = document.createElement("span");
  expLbl.textContent = `Export ${yr} Tax CSV`;
  exportBtn.append(tbIcon("download", "sm"), expLbl);
  exportBtn.addEventListener("click", () => {
    closeTaxSchedulePopover();
    downloadExport("tax_csv", { year: yr });
  });

  foot.append(viewBtn, exportBtn);
  pop.append(foot);
}

export function renderPortfolioRunwayStrip() {
  const strip = $("portfolio-runway-strip");
  const grid = $("portfolio-runway-grid");
  if (!strip || !grid) return;

  const p = state.portfolio;
  const ov = state.overview;
  const hasData = (ov?.total_all_transactions || 0) > 0;
  const totInv = Number(p?.total_investable_usd || 0);
  if (!p?.found || !hasData || totInv <= 0 || state.scope === "llc") {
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
  const annLlcBase = (Number(lSplit.baseline_usd || 0) / activeM) * 12;
  const annCombinedBase = annPersonalBase + annLlcBase;
  const annActiveBase = Number(k.annualized_baseline_usd || 0);
  const annActiveTotal = Number(k.annualized_total_usd || 0);

  // Active view withdrawal rate & runway (mirrors app/prompts.py)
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

  const showLlcDelta = state.scope === "combined" && annLlcBase > 0;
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
        } else if (state.scope === "personal" && annLlcBase > 0) {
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
    cap.hidden = !items.length;
    cap.textContent = items.length
      ? `Top ${items.length} merchants in ${ov.timeframe_label}`
      : "";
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
      : "Detected after 2+ billing cycles are imported";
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
    sub.className = "merchant-row-sub recurring-row-sub num";
    const catSpan = document.createElement("span");
    catSpan.className = "recurring-cat-name";
    catSpan.textContent = item.category_name || "Uncategorized";
    const sep1 = document.createElement("span");
    sep1.className = "merchant-sub-sep";
    sep1.setAttribute("aria-hidden", "true");
    sep1.textContent = "·";
    const nextSpan = document.createElement("span");
    nextSpan.className = "recurring-next-date";
    nextSpan.textContent = `Next est. ${item.next_expected_date}`;
    const sep2 = document.createElement("span");
    sep2.className = "merchant-sub-sep";
    sep2.setAttribute("aria-hidden", "true");
    sep2.textContent = "·";
    const occSpan = document.createElement("span");
    occSpan.className = "recurring-occ";
    occSpan.textContent = `${item.occurrences} charges`;
    sub.append(catSpan, sep1, nextSpan, sep2, occSpan);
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
  const isSheet = state.trendView === "sheet";

  const chartWrap = $("monthly-trend-container");
  const chartDrill = $("monthly-drilldown");
  const sheetSec = $("monthly-ledger-section");
  const stackToggle = $("trend-stack-toggle");
  const titleEl = $("trend-card-title");
  const captionEl = $("trend-caption");

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-trend-view]")).forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.trendView === state.trendView));
  });

  if (state.scope !== "combined" && state.trendMode !== "baseline") {
    state.trendMode = "baseline";
  }
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-trend-mode]")).forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.trendMode === state.trendMode));
  });

  if (stackToggle) stackToggle.hidden = isSheet || state.scope !== "combined";
  if (chartWrap) chartWrap.hidden = isSheet;
  if (sheetSec) sheetSec.hidden = !isSheet;

  if (titleEl) {
    titleEl.textContent = isSheet ? "Columnar Monthly Analysis Sheet" : "Monthly Spend Trend";
  }

  if (isSheet) {
    if (chartDrill) {
      chartDrill.hidden = true;
      chartDrill.replaceChildren();
    }
    if (captionEl) {
      captionEl.textContent = "Category × month cross-foot grid · Click column headers to sort or any cell to inspect";
    }
    renderMonthlyLedgerSheet(ov, series, lbl);
    return;
  }

  if (captionEl) {
    captionEl.textContent = "Select a month to inspect top categories";
  }

  if (state.selectedTrendMonth && !series.some((m) => m.month === state.selectedTrendMonth)) {
    state.selectedTrendMonth = "";
  }

  renderMonthlyTrendChart(chartWrap, series, state.trendMode, {
    llcLabel: lbl,
    selectedMonth: state.selectedTrendMonth,
    onSelectMonth: (ym) => {
      state.selectedTrendMonth = state.selectedTrendMonth === ym ? "" : ym;
      renderMonthlyTrendSection();
    },
  });

  const panel = chartDrill;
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

function formatShortMonthYear(ym) {
  if (!ym || ym.length < 7) return ym || "";
  const [y, m] = ym.split("-").map(Number);
  if (!y || !m) return ym;
  return new Date(y, m - 1, 1).toLocaleDateString("en-US", { month: "short", year: "numeric" });
}

function medianOfValues(values) {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

function renderMobileLedgerView(ov, series, lbl) {
  const host = $("ledger-mobile-view");
  if (!host) return null;
  host.replaceChildren();

  if (!series.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "Monthly category spending will appear here once transactions are imported.";
    host.append(empty);
    return null;
  }

  const n = series.length;
  if (state.ledgerMobMonthIdx < 0 || state.ledgerMobMonthIdx >= n) {
    state.ledgerMobMonthIdx = n - 1;
  }
  const activeIdx = state.ledgerMobMonthIdx;
  const activeMonth = series[activeIdx];
  const basis = state.ledgerBasis;
  const showOutliers = Boolean(state.ledgerOutliers);

  // Build full category matrix across series for 3M averages, outliers, and 3-bar sparklines
  const catMap = new Map();
  let monthSum = 0;
  series.forEach((m, colIdx) => {
    for (const c of m.top_categories || []) {
      const val = Number(basis === "baseline" ? (c.baseline_usd || 0) : (c.total_usd || 0));
      const baseVal = Number(c.baseline_usd || 0);
      const oneOffVal = Number(c.one_off_usd || 0);
      const cid = c.category_id || "__uncategorized__";
      if (!catMap.has(cid)) {
        catMap.set(cid, {
          category_id: cid,
          name: c.name || "Uncategorized",
          color: c.color || "var(--muted)",
          entity_scope: c.entity_scope || "personal",
          cells: series.map(() => ({ value: 0, baseline: 0, oneOff: 0 })),
        });
      }
      const entry = catMap.get(cid);
      entry.cells[colIdx].value += val;
      entry.cells[colIdx].baseline += baseVal;
      entry.cells[colIdx].oneOff += oneOffVal;
      if (colIdx === activeIdx) monthSum += val;
    }
  });

  const expectedMonthTotal = Number(
    basis === "baseline" ? (activeMonth.baseline_usd || 0) : (activeMonth.total_usd || 0),
  );
  const crossFootOk = Math.abs(monthSum - expectedMonthTotal) < 0.05;

  // 1. Month Stepper (< Dec 2026 >)
  const stepper = document.createElement("div");
  stepper.className = "ledger-mob-stepper";

  const prevBtn = document.createElement("button");
  prevBtn.type = "button";
  prevBtn.className = "ledger-mob-step-btn";
  prevBtn.setAttribute("aria-label", "Previous month");
  prevBtn.disabled = activeIdx <= 0;
  prevBtn.append(tbIcon("arrow-left", "sm"));
  prevBtn.addEventListener("click", () => {
    if (state.ledgerMobMonthIdx > 0) {
      state.ledgerMobMonthIdx -= 1;
      state.ledgerSelectedCell = null;
      renderMonthlyLedgerSheet(ov, series, lbl);
    }
  });

  const mid = document.createElement("div");
  mid.className = "ledger-mob-step-mid num";
  const monthTitle = document.createElement("strong");
  monthTitle.className = "ledger-mob-month-title";
  monthTitle.textContent = formatShortMonthYear(activeMonth.month);
  const monthSub = document.createElement("span");
  monthSub.className = "muted ledger-mob-month-sub";
  monthSub.textContent = `${crossFootOk ? "Cross-footed" : "Total"} · ${fmtUsd(monthSum)}`;
  mid.append(monthTitle, monthSub);

  const nextBtn = document.createElement("button");
  nextBtn.type = "button";
  nextBtn.className = "ledger-mob-step-btn";
  nextBtn.setAttribute("aria-label", "Next month");
  nextBtn.disabled = activeIdx >= n - 1;
  nextBtn.append(tbIcon("arrow-right", "sm"));
  nextBtn.addEventListener("click", () => {
    if (state.ledgerMobMonthIdx < n - 1) {
      state.ledgerMobMonthIdx += 1;
      state.ledgerSelectedCell = null;
      renderMonthlyLedgerSheet(ov, series, lbl);
    }
  });

  stepper.append(prevBtn, mid, nextBtn);

  // 2. Compact 2-Button Toggle Row (Incl. One-offs | Outliers >= +35%)
  const toggles = document.createElement("div");
  toggles.className = "ledger-mob-toggles";

  const basisBtn = document.createElement("button");
  basisBtn.type = "button";
  basisBtn.className = `ledger-mob-toggle-btn${basis === "total" ? " is-active" : ""}`;
  basisBtn.setAttribute("aria-pressed", String(basis === "total"));
  const basisSpan = document.createElement("span");
  basisSpan.textContent = basis === "total" ? "Incl. One-offs" : "Baseline Only";
  basisBtn.append(basisSpan);
  basisBtn.addEventListener("click", () => {
    state.ledgerBasis = state.ledgerBasis === "total" ? "baseline" : "total";
    renderMonthlyLedgerSheet(ov, series, lbl);
  });

  const outBtn = document.createElement("button");
  outBtn.type = "button";
  outBtn.className = `ledger-mob-toggle-btn${showOutliers ? " is-active" : ""}`;
  outBtn.setAttribute("aria-pressed", String(showOutliers));
  const outSpan = document.createElement("span");
  outSpan.textContent = "Outliers ≥ +35%";
  outBtn.append(outSpan);
  outBtn.addEventListener("click", () => {
    state.ledgerOutliers = !state.ledgerOutliers;
    renderMonthlyLedgerSheet(ov, series, lbl);
  });

  toggles.append(basisBtn, outBtn);

  // 3. Untruncated Category Cards with 3M Mini-Bars
  const cardsWrap = document.createElement("div");
  cardsWrap.className = "ledger-mobile-cards";

  // 3-month sparkline indices centered/anchored on activeIdx
  const sparkIndices = (() => {
    if (n <= 3) return series.map((_, i) => i);
    if (activeIdx === 0) return [0, 1, 2];
    if (activeIdx === n - 1) return [n - 3, n - 2, n - 1];
    return [activeIdx - 1, activeIdx, activeIdx + 1];
  })();

  const activeRows = [];
  for (const row of catMap.values()) {
    const activeCell = row.cells[activeIdx];
    if (Math.abs(activeCell.value) < 0.005) continue;
    const positiveVals = row.cells.map((c) => c.value).filter((v) => v > 0);
    const rowMedian = positiveVals.length >= 2 ? medianOfValues(positiveVals) : 0;
    const isOutlier = showOutliers && rowMedian >= 100 && activeCell.value >= rowMedian * 1.35;

    // 3M average (up to 3 prior months when available, otherwise the sparkline window)
    const priorStart = Math.max(0, activeIdx - 3);
    const priorSlice = activeIdx > 0
      ? row.cells.slice(priorStart, activeIdx).map((c) => c.value)
      : sparkIndices.map((i) => row.cells[i].value);
    const avg3m = priorSlice.length
      ? priorSlice.reduce((a, b) => a + b, 0) / priorSlice.length
      : activeCell.value;

    activeRows.push({
      ...row,
      activeCell,
      rowMedian,
      isOutlier,
      avg3m,
    });
  }

  activeRows.sort((a, b) => b.activeCell.value - a.activeCell.value || a.name.localeCompare(b.name));

  let mobileSelectedDetail = null;

  if (!activeRows.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = `No spending recorded in ${formatShortMonthYear(activeMonth.month)}.`;
    cardsWrap.append(p);
  } else {
    for (const row of activeRows) {
      const isSelected =
        Boolean(state.ledgerSelectedCell) &&
        state.ledgerSelectedCell.category_id === row.category_id &&
        state.ledgerSelectedCell.month === activeMonth.month;

      if (isSelected) {
        mobileSelectedDetail = {
          month: activeMonth.month,
          category_id: row.category_id,
          category_name: row.name,
          entity_scope: row.entity_scope,
          value: row.activeCell.value,
          baseline: row.activeCell.baseline,
          oneOff: row.activeCell.oneOff,
          rowMedian: row.rowMedian,
          isOutlier: row.isOutlier,
        };
      }

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `ledger-mob-card${row.isOutlier ? " is-outlier" : ""}${isSelected ? " is-selected" : ""}`;
      btn.setAttribute("aria-pressed", String(isSelected));
      btn.addEventListener("click", () => {
        if (isSelected) {
          jumpToMonthTransactions(activeMonth.month, row.category_id);
        } else {
          state.ledgerSelectedCell = { month: activeMonth.month, category_id: row.category_id };
          renderMonthlyLedgerSheet(ov, series, lbl);
        }
      });

      const left = document.createElement("span");
      left.className = "ledger-mob-card-left";

      const titleLine = document.createElement("span");
      titleLine.className = "ledger-mob-card-name";
      const sw = document.createElement("span");
      sw.className = "swatch";
      sw.style.background = row.color;
      const nm = document.createElement("span");
      nm.textContent = row.name;
      titleLine.append(sw, nm);
      if (row.entity_scope === "llc") {
        const tag = document.createElement("span");
        tag.className = "pill pill-llc";
        tag.textContent = lbl;
        titleLine.append(tag);
      }

      const subLine = document.createElement("span");
      subLine.className = "ledger-mob-card-sub num";
      const avgVal = row.avg3m;
      let statusTxt = "On pace";
      if (avgVal > 0) {
        const pct = Math.round(((row.activeCell.value - avgVal) / avgVal) * 100);
        if (row.isOutlier && pct > 0) {
          statusTxt = `+${pct}% spike`;
        } else if (Math.abs(pct) > 10) {
          statusTxt = `${pct > 0 ? "+" : ""}${pct}%`;
        }
      } else if (row.isOutlier) {
        statusTxt = "Spike";
      }
      const oneOffTxt = basis === "total" && row.activeCell.oneOff > 0.005
        ? ` · ${fmtUsd(row.activeCell.oneOff)} 1-off`
        : "";
      subLine.textContent = `3M avg ${fmtUsd(avgVal)} · ${statusTxt}${oneOffTxt}`;
      left.append(titleLine, subLine);

      const right = document.createElement("span");
      right.className = "ledger-mob-card-right";
      const amtEl = document.createElement("span");
      amtEl.className = "ledger-mob-card-amt num";
      amtEl.textContent = fmtUsd(row.activeCell.value);

      const spark = document.createElement("span");
      spark.className = "ledger-mob-spark";
      spark.setAttribute("aria-hidden", "true");
      const sparkMax = Math.max(1, ...sparkIndices.map((i) => row.cells[i].value));
      for (const sIdx of sparkIndices) {
        const bar = document.createElement("span");
        const hPx = Math.max(3, Math.round((row.cells[sIdx].value / sparkMax) * 16));
        bar.style.height = `${hPx}px`;
        if (sIdx === activeIdx) {
          bar.className = row.isOutlier ? "is-hot" : "is-cur";
        }
        spark.append(bar);
      }

      right.append(amtEl, spark);
      btn.append(left, right);
      cardsWrap.append(btn);
    }
  }

  host.append(stepper, toggles, cardsWrap);
  return mobileSelectedDetail;
}

function getVisibleLedgerSlice(series) {
  const n = series.length;
  const isNarrow = typeof window !== "undefined" && window.matchMedia?.("(max-width: 640px)")?.matches;
  if (isNarrow) {
    return {
      slice: series,
      mode: "mobile",
      start: 0,
      end: n,
      maxStart: 0,
    };
  }
  if (!state.ledgerShowAllMonths && n > 6) {
    const maxStart = Math.max(0, n - 6);
    if (state.ledgerPageStart < 0 || state.ledgerPageStart > maxStart) {
      state.ledgerPageStart = maxStart;
    }
    return {
      slice: series.slice(state.ledgerPageStart, state.ledgerPageStart + 6),
      mode: "desktop-window",
      start: state.ledgerPageStart,
      end: Math.min(n, state.ledgerPageStart + 6),
      maxStart,
    };
  }
  return { slice: series, mode: "all", start: 0, end: n, maxStart: 0 };
}

function renderMonthlyLedgerSheet(ov, series, lbl) {
  const tableEl = $("monthly-ledger-table");
  if (!tableEl) return;

  if (controllers.ledgerSortCtrl) {
    controllers.ledgerSortCtrl.destroy();
    controllers.ledgerSortCtrl = null;
  }

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-ledger-basis]")).forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.ledgerBasis === state.ledgerBasis));
  });
  const outBtn = $("ledger-outliers-toggle");
  if (outBtn) {
    outBtn.classList.toggle("is-active", Boolean(state.ledgerOutliers));
    outBtn.setAttribute("aria-pressed", String(Boolean(state.ledgerOutliers)));
  }

  const win = getVisibleLedgerSlice(series);
  const visibleSeries = win.slice;

  // Desktop 6-month / All pager
  const winPager = $("ledger-window-pager");
  if (winPager) {
    const showDesktopPager = series.length > 6 && win.mode !== "mobile";
    winPager.hidden = !showDesktopPager;
    if (showDesktopPager) {
      const prevBtn = $("ledger-win-prev");
      const nextBtn = $("ledger-win-next");
      const allBtn = $("ledger-win-all");
      const rangeEl = $("ledger-win-range");
      if (prevBtn) prevBtn.disabled = state.ledgerShowAllMonths || win.start <= 0;
      if (nextBtn) nextBtn.disabled = state.ledgerShowAllMonths || win.start >= win.maxStart;
      if (allBtn) {
        allBtn.classList.toggle("is-active", state.ledgerShowAllMonths);
        allBtn.setAttribute("aria-pressed", String(state.ledgerShowAllMonths));
      }
      if (rangeEl && visibleSeries.length) {
        rangeEl.textContent = `${visibleSeries[0].month} – ${visibleSeries[visibleSeries.length - 1].month}`;
      }
    }
  }

  // Keep selectedCell only if its month is visible
  if (
    state.ledgerSelectedCell &&
    !visibleSeries.some((m) => m.month === state.ledgerSelectedCell.month)
  ) {
    state.ledgerSelectedCell = null;
  }

  const mobileSelectedDetail = renderMobileLedgerView(ov, series, lbl);

  const result = renderColumnarLedgerSheet(tableEl, visibleSeries, {
    basis: state.ledgerBasis,
    showOutliers: state.ledgerOutliers,
    llcLabel: lbl,
    selectedCell: state.ledgerSelectedCell,
    sortState: state.ledgerSort,
    onSelectCell: (sel) => {
      state.ledgerSelectedCell = sel;
      renderMonthlyLedgerSheet(ov, series, lbl);
    },
    onDrilldown: (ym, catId) => {
      jumpToMonthTransactions(ym, catId);
    },
    onSortChange: (nextSort) => {
      state.ledgerSort = nextSort;
    },
  });
  controllers.ledgerSortCtrl = result.sortCtrl;

  // Cross-foot badge
  const cfBadge = $("ledger-crossfoot-badge");
  if (cfBadge) {
    if (visibleSeries.length && result.rowCount > 0) {
      cfBadge.hidden = false;
      cfBadge.className = `pill ${result.crossFootOk ? "pill-ok" : "pill-warm"} num`;
      cfBadge.textContent = result.crossFootOk
        ? `Cross-footed · ${fmtUsd(result.grandTotal)}`
        : `Total · ${fmtUsd(result.grandTotal)}`;
    } else {
      cfBadge.hidden = true;
    }
  }

  // Print header metadata
  const printMeta = $("ledger-print-meta");
  if (printMeta) {
    const scopeTitle = state.scope === "combined" ? `Combined (Personal + ${lbl})` : scopeLabel(state.scope);
    const basisTitle = state.ledgerBasis === "baseline" ? "Baseline Spend" : "Total Spend (incl. One-offs)";
    const spanText = visibleSeries.length
      ? `${visibleSeries[0].month} to ${visibleSeries[visibleSeries.length - 1].month}`
      : ov.timeframe_label;
    printMeta.textContent = `${scopeTitle} · ${basisTitle} · ${spanText} · Grand Total ${fmtExactUsd(result.grandTotal)} · Printed ${new Date().toLocaleDateString("en-US")}`;
  }

  // Cell drilldown inspector bar
  const drill = $("ledger-cell-drilldown");
  if (drill) {
    const d = (win.mode === "mobile" ? mobileSelectedDetail : result.selectedCellDetail) || result.selectedCellDetail;
    if (!d) {
      drill.hidden = true;
      drill.replaceChildren();
    } else {
      drill.hidden = false;
      drill.replaceChildren();

      const info = document.createElement("div");
      info.className = "ledger-drill-info";

      const titleRow = document.createElement("div");
      titleRow.className = "row-inline";
      const strong = document.createElement("strong");
      strong.textContent = `${d.category_name} · ${formatMonthLabel(d.month)}`;
      const amtPill = document.createElement("span");
      amtPill.className = "pill pill-accent num";
      amtPill.textContent = fmtExactUsd(d.value);
      titleRow.append(strong, amtPill);

      if (d.isOutlier && d.rowMedian > 0) {
        const pct = Math.round(((d.value - d.rowMedian) / d.rowMedian) * 100);
        const outPill = document.createElement("span");
        outPill.className = "pill pill-warm num";
        outPill.textContent = `+${pct}% vs ${fmtUsd(d.rowMedian)} median`;
        titleRow.append(outPill);
      }

      const subParts = [`Baseline ${fmtExactUsd(d.baseline)}`];
      if (d.oneOff > 0.005) subParts.push(`One-offs ${fmtExactUsd(d.oneOff)}`);
      const sub = document.createElement("div");
      sub.className = "muted num";
      sub.textContent = subParts.join(" · ");
      info.append(titleRow, sub);

      const drillActs = document.createElement("div");
      drillActs.className = "row-inline";
      const viewBtn = document.createElement("button");
      viewBtn.type = "button";
      viewBtn.className = "btn btn-primary btn-sm";
      const viewLbl = document.createElement("span");
      viewLbl.textContent = "View in Transactions";
      viewBtn.append(viewLbl, tbIcon("arrow-right", "sm"));
      viewBtn.addEventListener("click", () => jumpToMonthTransactions(d.month, d.category_id));

      const closeBtn = document.createElement("button");
      closeBtn.type = "button";
      closeBtn.className = "btn-icon btn-icon-ghost";
      closeBtn.setAttribute("aria-label", "Clear cell selection");
      closeBtn.append(tbIcon("close"));
      closeBtn.addEventListener("click", () => {
        state.ledgerSelectedCell = null;
        renderMonthlyLedgerSheet(ov, series, lbl);
      });

      drillActs.append(viewBtn, closeBtn);
      drill.append(info, drillActs);
    }
  }
}

export function wireOverviewEvents() {
  $("portfolio-runway-ask-btn")?.addEventListener("click", () => {
    actions.openAdvisorWithPrefill(
      `Using my Portfolio Planner net worth and fixed-income runway, compare my implied withdrawal rate and runway with vs. without ${llcLabel()} spend.`,
    );
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-trend-view]")).forEach((btn) => {
    btn.addEventListener("click", () => {
      state.trendView = btn.dataset.trendView === "sheet" ? "sheet" : "chart";
      renderMonthlyTrendSection();
    });
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-trend-mode]")).forEach((btn) => {
    btn.addEventListener("click", () => {
      state.trendMode = btn.dataset.trendMode;
      document.querySelectorAll("[data-trend-mode]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
      renderMonthlyTrendSection();
    });
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-ledger-basis]")).forEach((btn) => {
    btn.addEventListener("click", () => {
      state.ledgerBasis = btn.dataset.ledgerBasis === "baseline" ? "baseline" : "total";
      renderMonthlyTrendSection();
    });
  });

  $("ledger-outliers-toggle")?.addEventListener("click", () => {
    state.ledgerOutliers = !state.ledgerOutliers;
    renderMonthlyTrendSection();
  });

  $("ledger-win-prev")?.addEventListener("click", () => {
    const n = (state.overview?.monthly_trend || []).length;
    const maxStart = Math.max(0, n - 6);
    const cur = state.ledgerPageStart < 0 ? maxStart : state.ledgerPageStart;
    state.ledgerShowAllMonths = false;
    state.ledgerPageStart = Math.max(0, cur - 6);
    renderMonthlyTrendSection();
  });
  $("ledger-win-next")?.addEventListener("click", () => {
    const n = (state.overview?.monthly_trend || []).length;
    const maxStart = Math.max(0, n - 6);
    const cur = state.ledgerPageStart < 0 ? maxStart : state.ledgerPageStart;
    state.ledgerShowAllMonths = false;
    state.ledgerPageStart = Math.min(maxStart, cur + 6);
    renderMonthlyTrendSection();
  });
  $("ledger-win-all")?.addEventListener("click", () => {
    state.ledgerShowAllMonths = !state.ledgerShowAllMonths;
    renderMonthlyTrendSection();
  });

  $("ledger-print-btn")?.addEventListener("click", () => {
    printSection("#monthly-ledger-section", {
      title: "Spending Tracker — Columnar Monthly Analysis Sheet",
    });
  });

  let lastNarrow = typeof window !== "undefined" && Boolean(window.matchMedia?.("(max-width: 640px)")?.matches);
  const onResize = rafThrottle(() => {
    const nowNarrow = Boolean(window.matchMedia?.("(max-width: 640px)")?.matches);
    if (nowNarrow !== lastNarrow) {
      lastNarrow = nowNarrow;
      if (state.trendView === "sheet" && state.overview) {
        renderMonthlyTrendSection();
      }
    }
  });
  window.addEventListener("resize", onResize, { passive: true });

  if (!SUPPORTS_POPOVER) {
    document.addEventListener("click", (e) => {
      const pop = $("tax-schedule-popover");
      if (!pop || !pop.classList.contains(":popover-open")) return;
      const target = /** @type {HTMLElement | null} */ (e.target);
      if (target && (pop.contains(target) || target.closest?.(".kpi-tax-trigger"))) return;
      closeTaxSchedulePopover();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeTaxSchedulePopover();
    });
  }
}
