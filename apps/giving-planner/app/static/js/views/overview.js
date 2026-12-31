/* Giving Planner — Overview Dashboard, Topbar Counters & Shared Select/Datalist Population */

import {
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
  $("sample-banner").hidden = !ov.is_sample_data;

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
}
