/* Giving Planner — Overview Dashboard, Topbar Counters & Shared Select/Datalist Population */

import {
  fmtCompactUsd,
  fmtExactUsd,
  fmtUsd,
  renderCauseAllocationBars,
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

  const hasDaf =
    ov.has_daf_activity !== undefined
      ? Boolean(ov.has_daf_activity)
      : kpis.has_daf_activity !== undefined
        ? Boolean(kpis.has_daf_activity)
        : Boolean(
            Number(kpis.total_contributed_usd || 0) > 0 ||
              Number(kpis.daf_granted_usd || 0) > 0 ||
              kpis.daf_balance_usd != null ||
              (kpis.daf_holdings || []).length > 0,
          );

  const dafGranted = Number(kpis.daf_granted_usd || 0);
  const directGranted = Number(kpis.direct_granted_usd || 0);
  const matchGranted = Number(kpis.employer_match_granted_usd || 0);
  const channelParts = [];
  if (dafGranted > 0) channelParts.push(`${fmtUsd(dafGranted)} DAF`);
  if (directGranted > 0) channelParts.push(`${fmtUsd(directGranted)} Direct`);
  if (matchGranted > 0) channelParts.push(`${fmtUsd(matchGranted)} Match`);

  let grantedSub = "";
  if (channelParts.length >= 2) {
    grantedSub =
      kpis.annual_target_usd > 0
        ? `${channelParts.join(" · ")} · target ${fmtUsd(kpis.annual_target_usd)}/yr`
        : `${channelParts.join(" · ")} · ${kpis.org_count_granted || 0} orgs`;
  } else {
    grantedSub =
      kpis.annual_target_usd > 0
        ? `Annualized ${fmtUsd(kpis.annualized_granted_usd)} vs ${fmtUsd(kpis.annual_target_usd)} target`
        : `${kpis.org_count_granted || 0} orgs · ${kpis.grant_count || 0} grants · top-3 ${kpis.top3_concentration_pct || 0}%`;
  }

  const auditTotal = Number(kpis.total_active_orgs || 0);
  const auditFresh = Number(kpis.reviewed_active_count || 0);
  const auditDue = Number(kpis.overdue_orgs_count || 0) + Number(kpis.unreviewed_active_count || 0);

  let middleCards = [];
  if (hasDaf) {
    const taxSub =
      kpis.avoided_gain_usd > 0
        ? `Est. tax leverage ${fmtUsd(kpis.est_total_tax_leverage_usd)} (${fmtUsd(kpis.avoided_gain_usd)} gain avoided)`
        : `Est. deduction value ${fmtUsd(kpis.est_deduction_savings_usd)} · ${kpis.contrib_count || 0} transfer(s)`;

    const dafVal =
      kpis.daf_balance_usd !== null && kpis.daf_balance_usd !== undefined ? fmtUsd(kpis.daf_balance_usd) : "—";
    const holdingsCount = (kpis.daf_holdings || []).length;
    const dafSubParts = [];
    if (kpis.daf_balance_as_of) dafSubParts.push(`As of ${kpis.daf_balance_as_of}`);
    if (kpis.daf_cash_usd !== null && kpis.daf_cash_usd !== undefined) {
      dafSubParts.push(`Cash ${fmtUsd(kpis.daf_cash_usd)}`);
    } else if (holdingsCount > 0) {
      dafSubParts.push(`${holdingsCount} holding${holdingsCount === 1 ? "" : "s"}`);
    } else if (!kpis.daf_balance_as_of && kpis.daf_balance_source === "estimated_net_flows") {
      dafSubParts.push("Estimated net DAF flows");
    }
    const dafSub = dafSubParts.join(" · ") || "Import Positions CSV or log balance";

    middleCards = [
      { label: "DAF Contributed (FMV)", value: fmtUsd(kpis.total_contributed_usd), sub: taxSub },
      { label: "DAF Balance", value: dafVal, sub: dafSub },
    ];
  } else {
    const directDed = Number(kpis.direct_deductible_usd ?? directGranted);
    const directSav = Number(kpis.direct_est_deduction_savings_usd ?? 0);
    const dedSub =
      matchGranted > 0
        ? `Est. tax savings ${fmtUsd(directSav)} · ${fmtUsd(matchGranted)} match (non-deductible)`
        : `Est. tax savings ${fmtUsd(directSav)} · Schedule A direct gifts`;

    const cwaReq = Number(kpis.direct_cwa_required_count || 0);
    const cwaConf = Number(kpis.direct_cwa_confirmed_count || 0);
    const cwaMiss = Number(kpis.direct_cwa_missing_count || 0);
    const cwaVal = cwaReq > 0 ? `${cwaConf} / ${cwaReq} Confirmed` : "None Required";
    const cwaSub =
      cwaMiss > 0
        ? `${cwaMiss} direct gift${cwaMiss === 1 ? "" : "s"} ≥$250 missing receipt`
        : cwaReq > 0
          ? "All ≥$250 gifts substantiated"
          : "No direct gifts ≥$250 in window";

    middleCards = [
      { label: "Deductible Giving", value: fmtUsd(directDed), sub: dedSub },
      { label: "Receipts / CWA (≥$250)", value: cwaVal, sub: cwaSub },
    ];
  }

  const cards = [
    { label: `Granted (${ov.timeframe_label})`, value: fmtUsd(kpis.total_granted_usd), sub: grantedSub },
    ...middleCards,
    {
      label: "Audit Freshness",
      value: auditTotal ? `${auditFresh} / ${auditTotal} Fresh` : "No Orgs",
      sub:
        auditTotal === 0
          ? "Add or import organizations to track audits"
          : auditDue > 0
            ? `${auditDue} active org(s) due or unreviewed`
            : "All active recipients up to date",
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

  _renderPacingRunwayStrip(ov, kpis, hasAny, hasDaf);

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

  // Latest DAF holdings from Schwab Positions CSV (auto-hidden for direct-only or empty holdings)
  const holdings = hasDaf ? kpis.daf_holdings || [] : [];
  const showHoldings = holdings.length > 0;
  const hSection = $("daf-holdings-section");
  const hSub = $("daf-holdings-sub");
  const hList = $("daf-holdings-list");
  hList.replaceChildren();
  if (showHoldings) {
    hSection.hidden = false;
    if (hSub) {
      const subParts = [];
      if (kpis.daf_balance_as_of) subParts.push(`As of ${kpis.daf_balance_as_of}`);
      if (kpis.daf_balance_usd !== null && kpis.daf_balance_usd !== undefined) {
        subParts.push(`Total ${fmtExactUsd(kpis.daf_balance_usd)}`);
      }
      if (kpis.daf_cash_usd !== null && kpis.daf_cash_usd !== undefined) {
        subParts.push(`Cash ${fmtExactUsd(kpis.daf_cash_usd)}`);
      }
      hSub.textContent = subParts.join(" · ");
    }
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
    if (hSub) hSub.textContent = "";
  }

  // Keep Overview grid balanced in both 4-card (with DAF holdings) and 3-card (without) modes
  const cardsGrid = $("overview-cards-grid");
  const causeCard = $("overview-cause-card");
  const monthlyCard = $("overview-monthly-card");
  const radarCard = $("overview-radar-card");
  if (cardsGrid) {
    cardsGrid.classList?.toggle?.("no-daf-holdings", !showHoldings);
    if (causeCard && hSection && monthlyCard && radarCard) {
      if (showHoldings) {
        cardsGrid.append(causeCard, hSection, monthlyCard, radarCard);
      } else {
        cardsGrid.append(causeCard, radarCard, monthlyCard, hSection);
      }
    }
  }

  const monthlyTitle = $("monthly-flow-title");
  if (monthlyTitle) {
    monthlyTitle.textContent = hasDaf ? "Monthly DAF Inflows vs. Grants" : "Monthly Grants";
  }

  renderMonthlyFlowChart($("monthly-flow-host"), ov.monthly_trend, {
    hasDaf,
    undatedCount: hasDaf ? kpis.estimated_date_contribs : 0,
    undatedUsd: hasDaf ? kpis.estimated_date_contribs_usd : 0,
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
    const orgCount = (ov.organizations || []).length;
    if (orgCount === 0) {
      p.textContent = "No organizations tracked yet. Import a CSV or add one.";
    } else if (auditTotal === 0) {
      p.textContent = "No active recipients yet.";
    } else {
      p.textContent = "All active recipients are freshly audited with healthy 990 signals.";
    }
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

function _renderPacingRunwayStrip(ov, kpis, hasAny, hasDaf = true) {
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
  host.classList?.toggle?.("pacing-strip-direct", !hasDaf);
  if (disc) {
    disc.hidden = false;
    _syncPacingDisclosureOpen();
  }

  const pb = ov.portfolio_bridge || {};
  const pbConnected = Boolean(pb.found);
  const targetPct = Number(kpis.target_pct_of_portfolio ?? ov.settings?.target_pct_of_portfolio ?? 0);
  const annualTarget = Number(kpis.annual_target_usd || 0);
  const activeMonths = Math.max(1, Number(ov.active_months || 12));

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

  const portfolioCard = _makePacingCard({
    label: "Portfolio Pace",
    badgeText: pBadgeText,
    badgeClass: pBadgeClass,
    value: pValue,
    progress: pProgress,
    subs: pSubs,
  });

  const sumTextEl = $("pacing-summary-text");
  const sumBadgeEl = $("pacing-summary-badge");

  if (!hasDaf) {
    const directDed = Number(kpis.direct_deductible_usd ?? kpis.direct_granted_usd ?? 0);
    const annPace = Number(kpis.annualized_granted_usd || 0);
    const avgMonthlyDirect = directDed / activeMonths;
    let dBadgeText = `${kpis.org_count_granted || 0} orgs`;
    let dBadgeClass = "tb-badge";
    let dProgress = null;
    if (annualTarget > 0) {
      dProgress = annPace / annualTarget;
      const ratio = annPace / annualTarget;
      if (ratio >= 0.95) {
        dBadgeText = "On pace";
        dBadgeClass = "tb-badge tb-badge-ok";
      } else {
        dBadgeText = `${Math.round(ratio * 100)}% of target`;
        dBadgeClass = "tb-badge";
      }
    }
    const dSubs = [
      annualTarget > 0
        ? `Target ${fmtUsd(annualTarget)}/yr · ${fmtUsd(avgMonthlyDirect)}/mo direct avg`
        : `${fmtUsd(avgMonthlyDirect)}/mo direct avg · ${kpis.grant_count || 0} gifts in window`,
      kpis.direct_cwa_missing_count > 0
        ? `${kpis.direct_cwa_missing_count} receipt(s) ≥$250 pending confirmation`
        : "Direct Schedule A gifts — no DAF account required",
    ];
    host.append(
      portfolioCard,
      _makePacingCard({
        label: `Direct Giving Pace (${ov.timeframe_label})`,
        badgeText: dBadgeText,
        badgeClass: dBadgeClass,
        value: `${fmtUsd(annPace)}/yr`,
        progress: dProgress,
        subs: dSubs,
      }),
    );

    if (sumTextEl) {
      sumTextEl.textContent = `Giving Pace ${fmtCompactUsd(annPace)}/yr`;
    }
    if (sumBadgeEl) {
      const sbText = dBadgeText || (pBadgeText !== "Bridge offline" ? pBadgeText : "");
      sumBadgeEl.hidden = !sbText;
      sumBadgeEl.className = dBadgeClass;
      sumBadgeEl.textContent = sbText;
    }
    return;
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
    portfolioCard,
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
