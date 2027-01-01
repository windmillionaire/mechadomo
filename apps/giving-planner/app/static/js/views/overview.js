/* Giving Planner — Overview Dashboard, Topbar Counters & Shared Select/Datalist Population */

import {
  fmtCompactUsd,
  fmtExactUsd,
  fmtUsd,
  renderCauseAllocationBars,
  renderCauseDonut,
  renderMonthlyFlowChart,
} from "../../charts.js";
import { $ } from "../dom.js";
import { createOrgLink, switchLedgerSubview, switchTab } from "../routing.js";
import { appHooks, state } from "../state.js";

export function renderTopbarAndYears() {
  const ov = state.overview;
  if (!ov) return;
  const kpis = ov.kpis || {};
  $("sample-banner").hidden = !ov.is_sample_data || Boolean(state.user?.is_sample_workspace);

  // Populate calendar years dropdown
  const yrSel = $("year-select");
  yrSel.replaceChildren();
  for (const yr of ov.available_years || []) {
    const opt = document.createElement("option");
    opt.value = String(yr);
    opt.textContent = String(yr);
    yrSel.append(opt);
  }
  if (!state.year && ov.available_years?.length) state.year = String(ov.available_years[0]);
  yrSel.value = state.year;

  // Tab counters (.tb-count with inner <span> for optical centering)
  const attnCount = Number(kpis.overdue_orgs_count || 0) + Number(kpis.unreviewed_active_count || 0);
  const orgBadge = $("orgs-attention-badge");
  (orgBadge.querySelector("span") || orgBadge).textContent = String(attnCount);
  orgBadge.hidden = attnCount === 0;

  const draftSlates = (ov.slates || []).filter((s) => s.status === "draft").length;
  const slBadge = $("slates-count-badge");
  (slBadge.querySelector("span") || slBadge).textContent = String(draftSlates);
  slBadge.hidden = draftSlates === 0;
}

export function renderOverview() {
  const ov = state.overview;
  if (!ov) return;
  const kpis = ov.kpis || {};
  const hasAny =
    (ov.organizations?.length || 0) > 0 ||
    state.grants.length > 0 ||
    state.contributions.length > 0;
  $("empty-state-card").hidden = hasAny || !ov.can_seed_sample;

  const grid = $("kpi-grid");
  grid.replaceChildren();

  const targetNote =
    kpis.annual_target_usd > 0
      ? `Annualized ${fmtUsd(kpis.annualized_granted_usd)} vs ${fmtUsd(kpis.annual_target_usd)} target`
      : `${kpis.org_count_granted || 0} orgs · ${kpis.grant_count || 0} grants · top-3 ${kpis.top3_concentration_pct || 0}%`;

  const taxSub =
    kpis.avoided_gain_usd > 0
      ? `Est. tax leverage ${fmtUsd(kpis.est_total_tax_leverage_usd)} (${fmtUsd(kpis.avoided_gain_usd)} gain avoided)`
      : `Est. deduction value ${fmtUsd(kpis.est_deduction_savings_usd)} · ${kpis.contrib_count || 0} transfer(s)`;

  const dafVal =
    kpis.daf_balance_usd !== null && kpis.daf_balance_usd !== undefined ? fmtUsd(kpis.daf_balance_usd) : "—";
  const payoutStr =
    kpis.payout_ratio_pct !== null && kpis.payout_ratio_pct !== undefined
      ? `Payout ratio ${kpis.payout_ratio_pct.toFixed(0)}%`
      : "Import Positions CSV or log balance";
  const dafSub = kpis.daf_balance_as_of ? `As of ${kpis.daf_balance_as_of} · ${payoutStr}` : payoutStr;

  const auditTotal = Number(kpis.total_active_orgs || 0);
  const auditFresh = Number(kpis.reviewed_active_count || 0);
  const auditDue = Number(kpis.overdue_orgs_count || 0) + Number(kpis.unreviewed_active_count || 0);

  const cards = [
    { label: `Granted (${ov.timeframe_label})`, value: fmtUsd(kpis.total_granted_usd), sub: targetNote },
    { label: "DAF Contributed (FMV)", value: fmtUsd(kpis.total_contributed_usd), sub: taxSub },
    { label: "DAF Balance & Pacing", value: dafVal, sub: dafSub },
    {
      label: "Audit Freshness",
      value: auditTotal ? `${auditFresh} / ${auditTotal} Fresh` : "No Orgs",
      sub: auditDue > 0 ? `${auditDue} active org(s) due or unreviewed` : "All active recipients up to date",
    },
  ];

  for (const c of cards) {
    const el = document.createElement("div");
    el.className = "kpi-card";
    const lbl = document.createElement("div");
    lbl.className = "kpi-label";
    lbl.textContent = c.label;
    const val = document.createElement("div");
    val.className = "kpi-value num";
    val.textContent = c.value;
    const sub = document.createElement("div");
    sub.className = "kpi-sub";
    sub.textContent = c.sub;
    el.append(lbl, val, sub);
    grid.append(el);
  }

  _renderPacingRunwayStrip(ov, kpis, hasAny);

  const draftTotal = Number(kpis.draft_slate_total_usd || 0);
  const pfToggle = $("overview-proforma-toggle");
  const pfLabel = $("overview-proforma-label");
  const pfSummary = $("cause-proforma-summary");
  if (pfToggle && pfLabel) {
    pfToggle.hidden = draftTotal <= 0;
    pfLabel.textContent = `Include draft slate (+${fmtUsd(draftTotal)})`;
    if (draftTotal <= 0) state.includeDraftSlateProForma = false;
    pfToggle.setAttribute("aria-pressed", String(state.includeDraftSlateProForma));
  }

  let proFormaOpts = {};
  if (state.includeDraftSlateProForma && draftTotal > 0) {
    const byCause = new Map();
    let totalAdded = 0;
    for (const sl of ov.slates || []) {
      if (sl.status !== "draft") continue;
      for (const it of sl.items || []) {
        if (it.submitted_grant_id) continue;
        const amt = Math.max(0, Number(it.amount_usd || 0));
        if (amt <= 0) continue;
        const cid = it.cause_bucket_id || "unassigned";
        byCause.set(cid, (byCause.get(cid) || 0) + amt);
        totalAdded += amt;
      }
    }
    proFormaOpts = { proFormaByCause: byCause, proFormaTotalUsd: totalAdded };

    if (pfSummary) {
      const baseTot = (ov.cause_allocation || []).reduce((s, c) => s + Number(c.actual_usd || 0), 0);
      const afterTot = baseTot + totalAdded;
      let maxBefore = 0;
      let maxAfter = 0;
      for (const c of ov.cause_allocation || []) {
        const key = c.id || "unassigned";
        const tgt = Number(c.target_pct || 0);
        const beforePct = Number(c.actual_pct || 0);
        const afterPct = afterTot > 0 ? ((Number(c.actual_usd || 0) + (byCause.get(key) || 0)) / afterTot) * 100 : 0;
        maxBefore = Math.max(maxBefore, Math.abs(beforePct - tgt));
        maxAfter = Math.max(maxAfter, Math.abs(afterPct - tgt));
      }
      pfSummary.hidden = false;
      pfSummary.replaceChildren();
      const noteSpan = document.createElement("span");
      noteSpan.className = "meta-inline";
      noteSpan.style.marginTop = "0";
      noteSpan.textContent = `Pro-forma preview adds ${fmtUsd(totalAdded)} of unrecorded draft slate grants.`;
      const deltaBadge = document.createElement("span");
      deltaBadge.className =
        maxAfter < maxBefore - 0.05
          ? "tb-delta-pos"
          : maxAfter > maxBefore + 0.05
            ? "tb-delta-neg"
            : "tb-delta-flat";
      deltaBadge.textContent = `Max drift: ${maxBefore.toFixed(1)} pp → ${maxAfter.toFixed(1)} pp`;
      pfSummary.append(noteSpan, deltaBadge);
    }
  } else if (pfSummary) {
    pfSummary.hidden = true;
    pfSummary.replaceChildren();
  }

  $("cause-alloc-sub").textContent =
    ov.target_pct_sum && Math.abs(ov.target_pct_sum - 100) > 0.5
      ? `Cause targets currently sum to ${ov.target_pct_sum.toFixed(1)}% (adjust in Thesis).`
      : "Vertical ticks mark target weights.";

  renderCauseAllocationBars(
    $("cause-bars-host"),
    ov.cause_allocation,
    (causeId) => {
      state.orgCauseFilter = causeId;
      $("org-cause-filter").value = causeId;
      switchTab("orgs");
      appHooks.renderOrgsTable();
    },
    proFormaOpts,
  );

  renderCauseDonut($("cause-donut-host"), ov.cause_allocation);

  // Latest DAF holdings from Schwab Positions CSV
  const holdings = kpis.daf_holdings || [];
  const hSection = $("daf-holdings-section");
  const hList = $("daf-holdings-list");
  hList.replaceChildren();
  if (holdings.length) {
    hSection.hidden = false;
    for (const h of holdings) {
      const row = document.createElement("div");
      row.className = "holding-row";
      const left = document.createElement("div");
      const symSp = document.createElement("span");
      symSp.className = "strong";
      symSp.textContent = h.symbol || "";
      const descSp = document.createElement("span");
      descSp.className = "muted";
      descSp.textContent = h.description || "";
      left.append(symSp, " ", descSp);
      const right = document.createElement("div");
      right.className = "num strong";
      right.textContent = fmtExactUsd(h.market_value_usd);
      row.append(left, right);
      hList.append(row);
    }
  } else {
    hSection.hidden = true;
  }

  renderMonthlyFlowChart($("monthly-flow-host"), ov.monthly_trend, {
    undatedCount: kpis.estimated_date_contribs,
    undatedUsd: kpis.estimated_date_contribs_usd,
    onFixDates: () => {
      switchTab("ledger");
      switchLedgerSubview("contributions");
    },
  });

  // Attention Radar
  const attnHost = $("attention-list");
  attnHost.replaceChildren();
  const items = ov.attention_items || [];
  if (!items.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "All active recipients are freshly audited with healthy 990 signals.";
    attnHost.append(p);
  } else {
    for (const item of items) {
      const row = document.createElement("div");
      row.className = "attention-row";
      const left = document.createElement("div");
      const title = document.createElement("div");
      title.className = "row-inline";
      const pill = document.createElement("span");
      pill.className = `pill ${item.severity === "danger" ? "pill-danger" : "pill-warn"}`;
      pill.textContent = item.severity === "danger" ? "Action" : "Review";
      if (item.org_id) {
        title.append(pill, createOrgLink(item.org_id, item.org_name));
      } else {
        const nm = document.createElement("strong");
        nm.textContent = item.org_name;
        title.append(pill, nm);
      }
      const flags = document.createElement("div");
      flags.className = "meta-inline";
      flags.textContent = (item.flags || []).join(" · ");
      left.append(title, flags);

      row.append(left);
      if (item.org_id) {
        const btn = createOrgLink(item.org_id, "Inspect", {
          className: "btn btn-sm",
          ariaLabel: `Inspect ${item.org_name}`,
        });
        row.append(btn);
      } else if (item.kind === "estimated_dates") {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn btn-sm";
        btn.textContent = "Fix Dates";
        btn.addEventListener("click", () => {
          switchTab("ledger");
          switchLedgerSubview("contributions");
        });
        row.append(btn);
      }
      attnHost.append(row);
    }
  }
}

function _makePacingCard({ label, badgeText = "", badgeClass = "tb-badge", value, progress = null, subs = [] }) {
  const card = document.createElement("article");
  card.className = "pacing-card";

  const head = document.createElement("div");
  head.className = "pacing-head";
  const lbl = document.createElement("span");
  lbl.className = "kpi-label";
  lbl.textContent = label;
  head.append(lbl);
  if (badgeText) {
    const badge = document.createElement("span");
    badge.className = badgeClass;
    badge.textContent = badgeText;
    head.append(badge);
  }

  const valEl = document.createElement("div");
  valEl.className = "pacing-val num";
  valEl.textContent = value;

  card.append(head, valEl);

  if (progress !== null && progress !== undefined && !Number.isNaN(Number(progress))) {
    const clamped = Math.max(0, Math.min(1, Number(progress)));
    const bar = document.createElement("div");
    bar.className = "tb-progress pacing-progress";
    bar.setAttribute("aria-hidden", "true");
    const fill = document.createElement("div");
    fill.className = "tb-progress-fill";
    fill.style.setProperty("--progress", String(clamped));
    bar.append(fill);
    card.append(bar);
  }

  for (const s of subs) {
    if (!s) continue;
    const sub = document.createElement("div");
    sub.className = "pacing-sub";
    sub.textContent = s;
    card.append(sub);
  }
  return card;
}

let _pacingUserToggled = false;
const _pacingCompactMedia =
  typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? window.matchMedia("(max-width: 600px)")
    : null;

function _syncPacingDisclosureOpen() {
  const disc = $("pacing-disclosure");
  if (!disc || _pacingUserToggled) return;
  disc.open = !_pacingCompactMedia?.matches;
}

function _renderPacingRunwayStrip(ov, kpis, hasAny) {
  const host = $("pacing-runway-strip");
  const disc = $("pacing-disclosure");
  if (!host) return;
  host.replaceChildren();
  if (!hasAny) {
    host.hidden = true;
    if (disc) disc.hidden = true;
    return;
  }
  host.hidden = false;
  if (disc) {
    disc.hidden = false;
    _syncPacingDisclosureOpen();
  }

  const pb = ov.portfolio_bridge || {};
  const pbConnected = Boolean(pb.found);
  const targetPct = Number(kpis.target_pct_of_portfolio ?? ov.settings?.target_pct_of_portfolio ?? 0);
  const annualTarget = Number(kpis.annual_target_usd || 0);

  // 1. Portfolio & Spending Benchmark
  let pValue = "Portfolio unavailable";
  let pBadgeText = "Bridge offline";
  let pBadgeClass = "tb-badge";
  let pProgress = null;
  /** @type {string[]} */
  const pSubs = [];

  if (pbConnected) {
    const gPctPort = pb.giving_pct_of_portfolio;
    const gPctSpend = pb.giving_pct_of_spending;
    const totInv = Number(pb.total_investable_usd || 0);
    const taxableUsd = Number(pb.taxable_usd || 0);
    const targetAnnualFromPort =
      pb.target_annual_usd_from_portfolio ??
      (totInv > 0 && targetPct > 0 ? totInv * (targetPct / 100) : null);

    pValue = gPctPort !== null && gPctPort !== undefined ? `${Number(gPctPort).toFixed(2)}% of portfolio` : "—";
    if (targetPct > 0 && gPctPort !== null && gPctPort !== undefined) {
      const diff = Number(gPctPort) - targetPct;
      pProgress = Number(gPctPort) / targetPct;
      if (Math.abs(diff) < 0.05) {
        pBadgeText = "On target";
        pBadgeClass = "tb-delta-pos";
      } else if (diff > 0) {
        pBadgeText = `+${diff.toFixed(2)} pp vs target`;
        pBadgeClass = "tb-delta-pos";
      } else {
        pBadgeText = `${diff.toFixed(2)} pp vs target`;
        pBadgeClass = "tb-delta-flat";
      }
    } else if (pb.is_sample_portfolio) {
      pBadgeText = "Sample portfolio";
      pBadgeClass = "tb-badge";
    } else {
      pBadgeText = pb.as_of_date ? `As of ${pb.as_of_date}` : "Connected";
      pBadgeClass = "tb-badge tb-badge-ok";
    }

    const line1Parts = [];
    if (gPctSpend !== null && gPctSpend !== undefined) {
      line1Parts.push(`${Number(gPctSpend).toFixed(1)}% of annual spending`);
    }
    if (targetPct > 0) {
      line1Parts.push(
        targetAnnualFromPort ? `Target ${targetPct.toFixed(2)}% (${fmtUsd(targetAnnualFromPort)}/yr)` : `Target ${targetPct.toFixed(2)}%`,
      );
    }
    if (line1Parts.length) pSubs.push(line1Parts.join(" · "));

    const line2Parts = [];
    if (totInv > 0) line2Parts.push(`Investable ${fmtCompactUsd(totInv)}`);
    if (taxableUsd > 0) line2Parts.push(`Taxable ${fmtCompactUsd(taxableUsd)}`);
    if (pb.is_sample_portfolio && targetPct > 0) line2Parts.push("Sample portfolio");
    if (line2Parts.length) pSubs.push(line2Parts.join(" · "));
  } else {
    if (targetPct > 0) {
      pValue = `Target ${targetPct.toFixed(2)}% of portfolio`;
      pSubs.push("Connect Portfolio Planner to track live % of portfolio and spending.");
    } else {
      pValue = "Portfolio bridge offline";
      pSubs.push("Connect Portfolio Planner to benchmark giving against portfolio & spending.");
    }
    if (annualTarget > 0) {
      const annPace = Number(kpis.annualized_granted_usd || 0);
      pProgress = annPace / annualTarget;
      pSubs.push(`Annualized ${fmtUsd(annPace)} vs ${fmtUsd(annualTarget)} target`);
    }
  }

  // 2. Net DAF Accumulation
  const netAccum = Number(kpis.net_daf_accumulation_usd || 0);
  const totalContrib = Number(kpis.total_contributed_usd || 0);
  const dafGranted = Number(kpis.daf_granted_usd || 0);
  const directGranted = Number(kpis.direct_granted_usd || 0);
  const payoutPct = kpis.payout_ratio_pct;
  let accumBadge = "Balanced";
  let accumBadgeCls = "tb-badge";
  if (netAccum > 0 && payoutPct !== null && payoutPct !== undefined && Number(payoutPct) < 75) {
    accumBadge = "Building pool";
    accumBadgeCls = "tb-badge tb-badge-warm";
  } else if (netAccum < 0) {
    accumBadge = "Net drawdown";
    accumBadgeCls = "tb-badge tb-badge-ok";
  } else if (netAccum > 0) {
    accumBadge = "Net inflow";
    accumBadgeCls = "tb-badge";
  }
  const flowParts = [`${fmtUsd(totalContrib)} in`, `${fmtUsd(dafGranted)} DAF out`];
  if (directGranted > 0) flowParts.push(`${fmtUsd(directGranted)} direct`);
  const accumSubs = [
    flowParts.join(" · "),
    payoutPct !== null && payoutPct !== undefined
      ? `DAF payout ratio ${Number(payoutPct).toFixed(0)}% in window`
      : "No DAF inflows in active window",
  ];

  // 3. Recurring DAF Runway (Total Balance + Liquid Cash Pool)
  const dafBal = kpis.daf_balance_usd;
  const dafCash = kpis.daf_cash_usd;
  const recMonthly = Number(kpis.recurring_monthly_daf_usd || 0);
  const totalRunwayMo =
    kpis.recurring_runway_months !== null && kpis.recurring_runway_months !== undefined
      ? Number(kpis.recurring_runway_months)
      : dafBal !== null && dafBal !== undefined && recMonthly > 0
        ? Number(dafBal) / recMonthly
        : null;
  const cashRunwayMo =
    kpis.daf_cash_runway_months !== null && kpis.daf_cash_runway_months !== undefined
      ? Number(kpis.daf_cash_runway_months)
      : dafCash !== null && dafCash !== undefined && recMonthly > 0
        ? Number(dafCash) / recMonthly
        : null;
  const activeMonths = Math.max(1, Number(ov.active_months || 12));
  const avgMonthlyDaf = dafGranted > 0 ? dafGranted / activeMonths : 0;
  const avgRunwayMo =
    totalRunwayMo === null && dafBal !== null && dafBal !== undefined && avgMonthlyDaf > 0
      ? Number(dafBal) / avgMonthlyDaf
      : null;

  let rValue = "No recurring pace";
  let rBadgeText = "";
  let rBadgeClass = "tb-badge";
  /** @type {string[]} */
  const rSubs = [];

  if (totalRunwayMo !== null) {
    rValue = `${totalRunwayMo.toFixed(1)} mo runway`;
    if (cashRunwayMo !== null && cashRunwayMo < 2) {
      rBadgeText = "Low cash buffer";
      rBadgeClass = "tb-badge tb-badge-warm";
    } else if (totalRunwayMo >= 6) {
      rBadgeText = "Funded";
      rBadgeClass = "tb-badge tb-badge-ok";
    } else {
      rBadgeText = "Watch balance";
      rBadgeClass = "tb-badge tb-badge-warm";
    }
    if (dafCash !== null && dafCash !== undefined && cashRunwayMo !== null) {
      rSubs.push(`Cash pool ${fmtUsd(dafCash)} (${cashRunwayMo.toFixed(1)} mo)`);
    }
    rSubs.push(`Recurring DAF pace ${fmtUsd(recMonthly)}/mo`);
  } else if (avgRunwayMo !== null) {
    rValue = `~${avgRunwayMo.toFixed(1)} mo at avg pace`;
    rBadgeText = "Avg pace";
    rBadgeClass = "tb-badge";
    if (dafCash !== null && dafCash !== undefined) {
      rSubs.push(`Cash pool ${fmtUsd(dafCash)} · Avg DAF out ${fmtUsd(avgMonthlyDaf)}/mo`);
    } else {
      rSubs.push(`Based on ${fmtUsd(avgMonthlyDaf)}/mo avg DAF grants`);
    }
  } else if (recMonthly > 0) {
    rValue = `${fmtUsd(recMonthly)}/mo recurring`;
    rBadgeText = "No balance";
    rSubs.push("Log a DAF balance checkpoint to calculate runway.");
  } else if (dafCash !== null && dafCash !== undefined) {
    rValue = `${fmtUsd(dafCash)} cash pool`;
    rSubs.push("Log recurring DAF grants to estimate monthly runway.");
  } else {
    rSubs.push("Import Positions CSV or log recurring DAF grants to estimate runway.");
  }

  host.append(
    _makePacingCard({
      label: "Portfolio Pace",
      badgeText: pBadgeText,
      badgeClass: pBadgeClass,
      value: pValue,
      progress: pProgress,
      subs: pSubs,
    }),
    _makePacingCard({
      label: `Net DAF Flow (${ov.timeframe_label})`,
      badgeText: accumBadge,
      badgeClass: accumBadgeCls,
      value: fmtUsd(netAccum, true),
      subs: accumSubs,
    }),
    _makePacingCard({
      label: "Recurring DAF Runway",
      badgeText: rBadgeText,
      badgeClass: rBadgeClass,
      value: rValue,
      subs: rSubs,
    }),
  );

  // Compact 1-line summary for narrow-viewport disclosure bar
  const sumTextEl = $("pacing-summary-text");
  const sumBadgeEl = $("pacing-summary-badge");
  if (sumTextEl) {
    const parts = [];
    if (totalRunwayMo !== null) parts.push(`Runway ${totalRunwayMo.toFixed(1)} mo`);
    else if (avgRunwayMo !== null) parts.push(`Runway ~${avgRunwayMo.toFixed(1)} mo`);
    else parts.push("Pacing & Runway");
    const netSign = netAccum > 0 ? "+" : "";
    parts.push(`Net ${netSign}${fmtCompactUsd(netAccum)}`);
    sumTextEl.textContent = parts.join(" · ");
  }
  if (sumBadgeEl) {
    let sbText = "";
    let sbCls = "tb-badge";
    if (cashRunwayMo !== null && cashRunwayMo < 2) {
      sbText = "Low cash";
      sbCls = "tb-badge tb-badge-warm";
    } else if (accumBadge === "Building pool") {
      sbText = "Building pool";
      sbCls = "tb-badge tb-badge-warm";
    } else if (rBadgeText) {
      sbText = rBadgeText;
      sbCls = rBadgeClass;
    } else if (pBadgeText && pBadgeText !== "Bridge offline") {
      sbText = pBadgeText;
      sbCls = pBadgeClass;
    }
    sumBadgeEl.hidden = !sbText;
    sumBadgeEl.className = sbCls;
    sumBadgeEl.textContent = sbText;
  }
}

export function populateDatalistsAndSelects() {
  const causes = state.overview?.causes || [];
  const orgs = state.overview?.organizations || [];

  const cf = $("org-cause-filter");
  const curCf = cf.value;
  cf.replaceChildren(new Option("All Causes", ""), new Option("Unassigned", "unassigned"));
  for (const c of causes) cf.append(new Option(c.name, c.id));
  cf.value = curCf;

  const orgCause = $("org-ed-cause");
  orgCause.replaceChildren(new Option("— Unassigned —", ""));
  for (const c of causes) orgCause.append(new Option(c.name, c.id));

  const dl = $("orgs-datalist");
  dl.replaceChildren();
  for (const o of orgs) {
    const opt = document.createElement("option");
    opt.value = o.name;
    dl.append(opt);
  }
}

export function wireOverviewEvents() {
  $("overview-proforma-toggle")?.addEventListener("click", () => {
    state.includeDraftSlateProForma = !state.includeDraftSlateProForma;
    renderOverview();
  });
  const disc = $("pacing-disclosure");
  const summary = $("pacing-disclosure-summary");
  summary?.addEventListener("click", () => {
    _pacingUserToggled = true;
  });
  _pacingCompactMedia?.addEventListener?.("change", () => {
    if (disc && !_pacingUserToggled) {
      disc.open = !_pacingCompactMedia.matches;
    }
  });
}
