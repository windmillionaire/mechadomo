/* Quarterly Review Ritual (Overview Ribbon, 4-Step Checkup Dialog, Sign-Off Ledger) & Printable IPS Dossier (PORTFOLIO-3). */

import { closeDialog, openDialog, printSection } from "toolbox-ui";
import { fmtPct, fmtUsd } from "../../charts.js";
import { api, diffPlainDaysFromToday, localPlainDateIso } from "../api.js";
import { $, el, showToast, taxBucketLabel } from "../dom.js";
import { actions, state } from "../state.js";

function decisionBadgeClass(decision) {
  if (decision === "Stayed the Course") return "pill-ok";
  if (decision === "Rebalanced") return "pill-info";
  return "pill-warm";
}

function buildReviewLedgerTable(logs, { ariaLabel = "Past portfolio reviews" } = {}) {
  const tbody = el("tbody");
  for (const r of logs) {
    const driftLabel =
      Number(r.drift_count || 0) > 0 ? `${r.drift_count} out of band` : "Within bands";
    tbody.append(
      el(
        "tr",
        {},
        el("th", { scope: "row", className: "num", textContent: r.reviewed_at || "" }),
        el(
          "td",
          { "data-label": "Decision" },
          el("span", { className: `pill ${decisionBadgeClass(r.decision)}`, textContent: r.decision || "Stayed the Course" }),
        ),
        el("td", { className: "num strong", "data-label": "Net Worth", textContent: fmtUsd(r.total_value_usd) }),
        el("td", { className: "muted", "data-label": "Drift", textContent: driftLabel }),
        el("td", { "data-label": "Note", textContent: r.note || "—" }),
      ),
    );
  }
  return el(
    "div",
    { className: "tb-table-wrapper stackable", tabIndex: 0, role: "region", "aria-label": ariaLabel },
    el(
      "table",
      {},
      el(
        "thead",
        {},
        el(
          "tr",
          {},
          el("th", { scope: "col", textContent: "Date" }),
          el("th", { scope: "col", textContent: "Decision" }),
          el("th", { scope: "col", className: "num", textContent: "Net Worth" }),
          el("th", { scope: "col", textContent: "Drift" }),
          el("th", { scope: "col", textContent: "Note" }),
        ),
      ),
      tbody,
    ),
  );
}

/**
 * Calm Review Cadence Ribbon at the top of Overview.
 */
export function renderOverviewReviewRibbon(ov) {
  const ribbon = $("overview-review-ribbon");
  if (!ribbon) return;
  ribbon.replaceChildren();
  const rs = ov?.review_status;
  if (!rs || !(ov.accounts || []).length) {
    ribbon.hidden = true;
    return;
  }

  ribbon.hidden = false;
  const isOnTrack = rs.status === "on_track";
  ribbon.className = `review-ribbon tb-no-print${isOnTrack ? " on-track" : ""}`;

  const statusMeta = {
    on_track: { cls: "pill-ok", label: `${rs.cadence_label} · On Track` },
    due_soon: { cls: "pill-warm", label: `${rs.cadence_label} Review Due` },
    overdue: { cls: "pill-danger", label: `${rs.cadence_label} · Overdue` },
    never_reviewed: { cls: "pill-warm", label: `${rs.cadence_label} · Not Logged` },
  }[rs.status] || { cls: "", label: rs.cadence_label || "Review" };

  const detailParts = [];
  if (rs.last_reviewed_at) {
    detailParts.push(`Last reviewed ${rs.last_reviewed_at}`);
    if (isOnTrack && rs.next_review_due) {
      detailParts.push(`Next due ${rs.next_review_due}`);
    } else if (rs.status === "overdue" && rs.days_until_due < 0) {
      detailParts.push(`${Math.abs(rs.days_until_due)}d overdue`);
    } else if (rs.status === "due_soon") {
      detailParts.push(`Due in ${rs.days_until_due}d`);
    }
  } else {
    detailParts.push(`No ${String(rs.cadence_label || "periodic").toLowerCase()} sign-off logged yet`);
  }

  const staleCount = (rs.stale_accounts || []).length;
  if (staleCount > 0) {
    detailParts.push(`${staleCount} stale ${staleCount === 1 ? "account" : "accounts"}`);
  }
  const driftCount = Number(ov.drift_count || 0);
  if (driftCount > 0) {
    detailParts.push(`${driftCount} ${driftCount === 1 ? "sleeve" : "sleeves"} out of band`);
  }

  const mobileMetaParts = [];
  if (driftCount > 0) mobileMetaParts.push(`${driftCount} out of band`);
  else if (staleCount > 0) mobileMetaParts.push(`${staleCount} stale`);
  else if (rs.next_review_due && isOnTrack) mobileMetaParts.push(`Next ${rs.next_review_due}`);

  ribbon.append(
    el(
      "div",
      { className: "row-inline review-ribbon-copy" },
      el("span", { className: `pill ${statusMeta.cls} review-ribbon-pill`, textContent: statusMeta.label }),
      el("span", { className: "review-ribbon-text review-ribbon-desktop-text", textContent: detailParts.join(" · ") }),
      el(
        "span",
        { className: "review-ribbon-mobile-text" },
        el("strong", { textContent: statusMeta.label }),
        mobileMetaParts.length ? el("span", { className: "muted", textContent: ` · ${mobileMetaParts.join(" · ")}` }) : null,
      ),
    ),
    el(
      "div",
      { className: "row-inline review-ribbon-actions" },
      el("button", {
        type: "button",
        className: "btn btn-sm review-ribbon-print-btn",
        textContent: "Print IPS Dossier",
        onClick: () => printIpsDossier(),
      }),
      el(
        "button",
        {
          type: "button",
          className: `btn btn-sm ${isOnTrack ? "" : "btn-primary"}`,
          onClick: () => openReviewCheckupDialog(),
        },
        el("span", { className: "label-desktop", textContent: isOnTrack ? "Review Sheet" : "Complete Review" }),
        el("span", { className: "label-mobile", textContent: "Review" }),
      ),
    ),
  );
}

/**
 * Quiet Review Sign-Off Ledger on Targets tab (below Review Cadence bar).
 */
export function renderTargetsReviewLedger(ov = state.overview) {
  const host = $("targets-review-ledger");
  if (!host) return;
  host.replaceChildren();
  const logs = ov?.review_logs || [];
  if (!logs.length) {
    host.hidden = true;
    return;
  }
  host.hidden = false;
  host.append(
    el(
      "div",
      { className: "row-between", style: { marginBottom: "0.45rem" } },
      el("strong", { style: { fontSize: "0.9rem" }, textContent: "Review Sign-Off Ledger" }),
      el("span", { className: "muted", style: { fontSize: "0.78rem" }, textContent: "Included in Printed IPS Dossier" }),
    ),
    buildReviewLedgerTable(logs.slice(0, 10), { ariaLabel: "Portfolio review sign-off ledger" }),
  );
}

function updateCheckupStepProgress() {
  const stepsRoot = $("review-checkup-steps");
  const pill = $("review-step-progress");
  if (!stepsRoot || !pill) return;
  const chks = /** @type {HTMLInputElement[]} */ (Array.from(stepsRoot.querySelectorAll(".review-step-chk")));
  const done = chks.filter((c) => c.checked).length;
  for (const c of chks) {
    c.closest(".review-step-card")?.classList.toggle("is-checked", c.checked);
  }
  pill.textContent = `${done} of ${chks.length} checks verified`;
  pill.className = `pill num ${done === chks.length && chks.length > 0 ? "pill-ok" : ""}`;
}

function setReviewDecision(decision) {
  state.reviewDecision = decision || "Stayed the Course";
  document.querySelectorAll(".review-decision-chip").forEach((chip) => {
    chip.setAttribute("aria-pressed", chip.getAttribute("data-decision") === state.reviewDecision ? "true" : "false");
  });
}

/**
 * Populate and open the 4-Step Quarterly Checkup & Sign-Off Sheet dialog.
 */
export function openReviewCheckupDialog() {
  const ov = state.overview;
  const dlg = /** @type {HTMLDialogElement | null} */ ($("review-checkup-dialog"));
  if (!ov || !dlg) return;

  const rs = ov.review_status || {};
  const todayIso = localPlainDateIso();
  const titleEl = $("review-checkup-title");
  if (titleEl) {
    titleEl.textContent = `${rs.cadence_label || "Quarterly"} Checkup Sheet`;
  }
  if ($("review-signoff-date")) {
    $("review-signoff-date").textContent = todayIso;
  }

  const stepsRoot = $("review-checkup-steps");
  stepsRoot.replaceChildren();

  // Step 1: Statement Freshness & Reconciliation
  const accounts = ov.accounts || [];
  const staleCount = accounts.filter((a) => a.is_stale).length;
  const unrecCount = accounts.filter((a) => a.reconciled === false).length;
  const step1Badge =
    staleCount > 0 || unrecCount > 0
      ? el("span", {
          className: `pill ${unrecCount > 0 ? "pill-danger" : "pill-warm"}`,
          textContent: [
            staleCount > 0 ? `${staleCount} stale` : "",
            unrecCount > 0 ? `${unrecCount} unreconciled` : "",
          ]
            .filter(Boolean)
            .join(" · "),
        })
      : el("span", { className: "pill pill-ok", textContent: "Fresh & reconciled" });

  const step1Items = el("div", { className: "review-step-items" });
  if (!accounts.length) {
    step1Items.append(el("span", { className: "muted", textContent: "No accounts tracked yet." }));
  } else {
    for (const acc of accounts) {
      const diff = Number(acc.reconciliation_diff_usd || 0);
      const maskTxt = acc.account_mask ? ` (${acc.account_mask})` : "";
      const dateBadge = acc.is_stale
        ? el("span", { className: "pill pill-warm num", textContent: `${acc.as_of_date || "No date"} (${acc.days_old ?? "?"}d stale)` })
        : el("span", { className: "muted num", textContent: acc.as_of_date || "No snapshot" });
      const recBadge =
        acc.reconciled === false
          ? el("span", {
              className: "pill pill-danger num",
              textContent: `${fmtUsd(diff, true)} vs reported`,
            })
          : el("span", { className: "pill pill-ok", textContent: "Reconciled" });

      step1Items.append(
        el(
          "div",
          { className: "review-step-row" },
          el(
            "span",
            { className: "review-step-row-label" },
            el("span", { textContent: acc.name }),
            maskTxt ? el("span", { className: "muted num", textContent: maskTxt }) : null,
          ),
          el("span", { className: "row-inline review-step-row-end" }, dateBadge, recBadge),
        ),
      );
    }
  }

  // Step 2: Drift Bands & Guardrails
  const breachedLeaves = (ov.leaf_allocations || []).filter((b) => b.breached);
  const guardrails = ov.guardrails || [];
  const grIssues = guardrails.filter((g) => g.status === "breach" || g.status === "warn");
  const step2Badge =
    breachedLeaves.length > 0
      ? el("span", {
          className: "pill pill-warm num",
          textContent: `${breachedLeaves.length} ${breachedLeaves.length === 1 ? "sleeve" : "sleeves"} out of band`,
        })
      : el("span", { className: "pill pill-ok", textContent: "Within bands" });

  const step2Items = el("div", { className: "review-step-items" });
  if (!breachedLeaves.length) {
    step2Items.append(
      el(
        "div",
        { className: "review-step-row" },
        el("span", { textContent: "Target Allocation Drift" }),
        el("span", { className: "pill pill-ok", textContent: "All sleeves inside band" }),
      ),
    );
  } else {
    for (const b of breachedLeaves) {
      step2Items.append(
        el(
          "div",
          { className: "review-step-row" },
          el(
            "span",
            { className: "review-step-row-label" },
            el("span", { textContent: b.name }),
            el("span", { className: "muted num", style: { marginLeft: "0.35rem" }, textContent: `${fmtPct(b.actual_pct)} / ${fmtPct(b.target_pct)}` }),
          ),
          el("span", {
            className: `pill num review-step-row-end ${b.drift_pct > 0 ? "pill-warm" : "pill-info"}`,
            title: `${fmtPct(b.drift_pct, true)} ${b.drift_pct > 0 ? "Overweight" : "Underweight"}`,
            textContent: fmtPct(b.drift_pct, true),
          }),
        ),
      );
    }
  }
  step2Items.append(
    el(
      "div",
      { className: "review-step-row" },
      el("span", { textContent: "Policy Guardrails" }),
      grIssues.length
        ? el("span", { className: "pill pill-warm", textContent: `${grIssues.length} warning / breach` })
        : el("span", { className: "pill pill-ok", textContent: `All ${guardrails.length} pass` }),
    ),
  );

  // Step 3: Cash Drag, Tax Lots & Maturing Bonds
  const holdings = ov.holdings || [];
  const totalCashUsd = holdings
    .filter((h) => h.is_cash || h.asset_kind === "cash")
    .reduce((s, h) => s + Number(h.effective_value_usd || 0), 0);
  const cashBucket = (ov.leaf_allocations || []).find(
    (b) => b.slug === "cash" || String(b.name || "").toLowerCase().includes("cash"),
  );
  const cashTargetUsd = cashBucket ? Number(cashBucket.target_usd || 0) : 0;
  const cashDiff = totalCashUsd - cashTargetUsd;

  const lossLots = holdings.filter(
    (h) => h.tax_bucket === "taxable" && !h.is_cash && h.unrealized_gain_usd != null && Number(h.unrealized_gain_usd) < -1,
  );
  const totalLossUsd = lossLots.reduce((s, h) => s + Math.abs(Number(h.unrealized_gain_usd || 0)), 0);

  const soonBonds = holdings
    .filter((h) => {
      if (!h.maturity_date) return false;
      const days = diffPlainDaysFromToday(h.maturity_date);
      return days != null && days >= -14 && days <= 90;
    })
    .sort((a, b) => String(a.maturity_date).localeCompare(String(b.maturity_date)));

  const step3Items = el(
    "div",
    { className: "review-step-items" },
    el(
      "div",
      { className: "review-step-row" },
      el("span", { textContent: "Idle Cash" }),
      el("span", {
        className: "num",
        textContent: cashBucket
          ? `${fmtUsd(totalCashUsd)} vs ${fmtUsd(cashTargetUsd)} target (${fmtUsd(cashDiff, true)})`
          : fmtUsd(totalCashUsd),
      }),
    ),
    el(
      "div",
      { className: "review-step-row" },
      el("span", { textContent: "Taxable Loss Lots" }),
      el("span", {
        className: "num",
        textContent: lossLots.length
          ? `${lossLots.length} ${lossLots.length === 1 ? "lot" : "lots"} (-${fmtUsd(totalLossUsd)} est. loss)`
          : "None below cost basis",
      }),
    ),
    el(
      "div",
      { className: "review-step-row" },
      el("span", { textContent: "Bonds Maturing ≤ 90 Days" }),
      el("span", {
        className: "num",
        textContent: soonBonds.length
          ? `${soonBonds.length} bond(s) · next ${soonBonds[0].maturity_date} (${fmtUsd(soonBonds[0].effective_value_usd)})`
          : "None maturing within 90 days",
      }),
    ),
  );

  const buildStepCard = (stepId, labelText, badgeEl, itemsEl, defaultChecked = false) => {
    const chk = el("input", {
      type: "checkbox",
      className: "review-step-chk",
      checked: defaultChecked,
      dataset: { stepId },
    });
    chk.addEventListener("change", updateCheckupStepProgress);
    return el(
      "div",
      { className: `review-step-card${defaultChecked ? " is-checked" : ""}`, id: stepId },
      el(
        "div",
        { className: "review-step-head" },
        el("label", { className: "review-step-check-lbl" }, chk, el("span", { textContent: labelText })),
        badgeEl,
      ),
      itemsEl,
    );
  };

  const pol = ov.policy || {};
  stepsRoot.append(
    buildStepCard(
      "review-step-1",
      "1. Statement Freshness & Reconciliation",
      step1Badge,
      step1Items,
      staleCount === 0 && unrecCount === 0 && accounts.length > 0,
    ),
    buildStepCard(
      "review-step-2",
      `2. Drift Bands & IPS Guardrails (±${pol.drift_abs_threshold_pct ?? 3}% abs / ±${pol.drift_rel_threshold_pct ?? 25}% rel)`,
      step2Badge,
      step2Items,
      breachedLeaves.length === 0 && grIssues.length === 0,
    ),
    buildStepCard(
      "review-step-3",
      "3. Cash Drag, Tax Lots & Maturing Bonds",
      el("span", { className: "pill pill-info", textContent: "3 items summarized" }),
      step3Items,
      false,
    ),
  );

  updateCheckupStepProgress();
  setReviewDecision("Stayed the Course");
  if ($("review-note-input")) $("review-note-input").value = "";

  const dlgLedgerWrap = $("review-dialog-ledger-wrap");
  if (dlgLedgerWrap) {
    dlgLedgerWrap.replaceChildren();
    const logs = ov.review_logs || [];
    if (logs.length) {
      dlgLedgerWrap.hidden = false;
      dlgLedgerWrap.append(
        el("strong", { style: { fontSize: "0.86rem", display: "block", marginBottom: "0.4rem" }, textContent: "Recent Review Sign-Offs" }),
        buildReviewLedgerTable(logs.slice(0, 5), { ariaLabel: "Recent review sign-offs" }),
      );
    } else {
      dlgLedgerWrap.hidden = true;
    }
  }

  // Open without forcing text-input focus (mobile keyboard safety)
  openDialog(dlg);
}

/**
 * Populate the hidden-on-screen, print-only 2-Page IPS & Household Account Directory Dossier.
 */
export function renderPrintIpsDossier(ov = state.overview) {
  const host = $("print-ips-dossier");
  if (!host) return;
  host.replaceChildren();
  if (!ov) return;

  const pol = ov.policy || {};
  const rs = ov.review_status || {};
  const todayIso = localPlainDateIso();
  const fee = ov.fee_summary || {};
  const leaves = ov.leaf_allocations || [];
  const accounts = ov.accounts || [];
  const outsideAssets = pol.outside_assets || [];
  const logs = ov.review_logs || [];

  const prefLabel = (p) =>
    ({ taxable: "Taxable", tax_deferred: "Tax-Deferred", tax_free: "Tax-Free (Roth/HSA)", any: "Any" }[p] || "Any");

  // Masthead
  host.append(
    el(
      "div",
      { className: "tb-print-header ips-print-masthead" },
      el(
        "div",
        {},
        el("div", { className: "ips-print-kicker", textContent: "Mechadomo · Portfolio Planner" }),
        el("h1", { className: "ips-print-title", textContent: "Investment Policy Statement & Portfolio Dossier" }),
      ),
      el(
        "div",
        { className: "ips-print-meta num" },
        el("div", { textContent: `Prepared: ${todayIso}` }),
        el("div", {
          textContent: `Last Reviewed: ${rs.last_reviewed_at || "Not logged"} · Cadence: ${rs.cadence_label || "Quarterly"}`,
        }),
      ),
    ),
  );

  // Section 1: Investment Policy Contract & Guardrails
  const ipsNotes = String(pol.ips_notes || "").trim();
  const ruleBoxes = [
    { k: "Drift Bands", v: `±${pol.drift_abs_threshold_pct ?? 3}% abs / ±${pol.drift_rel_threshold_pct ?? 25}% rel` },
    { k: "Flyer / Single-Stock Cap", v: `${pol.max_flyer_sleeve_pct ?? 5}% / ${pol.max_single_stock_pct ?? 2.5}% Core` },
    { k: "Tax Rates (LTCG / STCG)", v: `${pol.default_ltcg_rate_pct ?? 15}% / ${pol.default_stcg_rate_pct ?? 32}%` },
    {
      k: "Legacy Mode · Min Trade",
      v: `${pol.legacy_handling_mode === "include_no_sell" ? "Count & Dilute" : "Carve-Out"} · ${fmtUsd(pol.min_trade_usd ?? 250)}`,
    },
  ];
  host.append(
    el(
      "section",
      { className: "ips-print-section tb-print-keep" },
      el("h2", { className: "ips-print-sec-title", textContent: "1. Investment Policy Contract & Guardrails" }),
      el("blockquote", {
        className: "ips-print-quote",
        textContent:
          ipsNotes ||
          "No written IPS statement recorded yet. Add your personal rebalancing and behavioral contract under Targets → Investment Policy Statement (IPS) Notes.",
      }),
      el(
        "div",
        { className: "ips-print-rules-grid" },
        ruleBoxes.map((rb) =>
          el(
            "div",
            { className: "ips-print-rule-box" },
            el("span", { className: "ips-rule-k", textContent: rb.k }),
            el("span", { className: "ips-rule-v num", textContent: rb.v }),
          ),
        ),
      ),
    ),
  );

  // Section 2: Target vs. Actual Allocation
  const feeCaption =
    Number(fee.annual_fee_usd || 0) > 0
      ? ` · Weighted ER ${Number(fee.weighted_expense_ratio_pct || 0).toFixed(2)}% (${fmtUsd(fee.annual_fee_usd)}/yr)`
      : "";
  const allocSummary =
    Number(ov.legacy_value_usd || 0) > 0
      ? `Core ${fmtUsd(ov.core_value_usd)} · Total ${fmtUsd(ov.total_value_usd)}${feeCaption}`
      : `Total ${fmtUsd(ov.total_value_usd)}${feeCaption}`;

  host.append(
    el(
      "section",
      { className: "ips-print-section tb-print-keep" },
      el("h2", { className: "ips-print-sec-title", textContent: `2. Target vs. Actual Allocation (${allocSummary})` }),
      el(
        "table",
        { className: "ips-print-table" },
        el(
          "thead",
          {},
          el(
            "tr",
            {},
            el("th", { scope: "col", textContent: "Asset Bucket" }),
            el("th", { scope: "col", className: "num", textContent: "Target" }),
            el("th", { scope: "col", className: "num", textContent: "Actual" }),
            el("th", { scope: "col", className: "num", textContent: "Balance" }),
            el("th", { scope: "col", className: "num", textContent: "Drift" }),
            el("th", { scope: "col", textContent: "Preferred Location" }),
          ),
        ),
        el(
          "tbody",
          {},
          leaves.map((b) =>
            el(
              "tr",
              {},
              el("td", {}, el("strong", { textContent: b.name })),
              el("td", { className: "num", textContent: fmtPct(b.target_pct) }),
              el("td", { className: "num", textContent: fmtPct(b.actual_pct) }),
              el("td", { className: "num", textContent: fmtUsd(b.actual_usd) }),
              el("td", { className: "num", textContent: fmtPct(b.drift_pct, true) }),
              el("td", { textContent: prefLabel(b.preferred_tax_bucket) }),
            ),
          ),
        ),
      ),
    ),
  );

  // Section 3: Masked Household Account Directory (Offline Binder Reference)
  const acctBody = el(
    "tbody",
    {},
    accounts.length
      ? accounts.map((a) =>
          el(
            "tr",
            {},
            el("td", {}, el("strong", { textContent: a.name })),
            el("td", { textContent: a.institution || "—" }),
            el("td", { className: "num", textContent: a.account_mask || "—" }),
            el("td", { textContent: taxBucketLabel(a.tax_bucket) }),
            el("td", { className: "num", textContent: a.as_of_date || "—" }),
            el("td", { textContent: a.reconciled === false ? "Check diff" : "Reconciled" }),
            el("td", { className: "num strong", textContent: fmtUsd(a.total_value_usd) }),
          ),
        )
      : [el("tr", {}, el("td", { colSpan: 7, textContent: "No accounts recorded." }))],
  );

  const dirSection = el(
    "section",
    { className: "ips-print-section tb-print-keep" },
    el("h2", { className: "ips-print-sec-title", textContent: "3. Household Account Directory (Offline Binder Reference)" }),
    el(
      "table",
      { className: "ips-print-table" },
      el(
        "thead",
        {},
        el(
          "tr",
          {},
          el("th", { scope: "col", textContent: "Account" }),
          el("th", { scope: "col", textContent: "Institution" }),
          el("th", { scope: "col", textContent: "Mask" }),
          el("th", { scope: "col", textContent: "Tax Bucket" }),
          el("th", { scope: "col", textContent: "As-Of" }),
          el("th", { scope: "col", textContent: "Status" }),
          el("th", { scope: "col", className: "num", textContent: "Balance" }),
        ),
      ),
      acctBody,
    ),
  );

  if (outsideAssets.length > 0) {
    dirSection.append(
      el("div", { className: "ips-print-subhead", textContent: "Outside / Illiquid Assets (Excluded from Allocation Targets)" }),
      el(
        "table",
        { className: "ips-print-table" },
        el(
          "thead",
          {},
          el(
            "tr",
            {},
            el("th", { scope: "col", textContent: "Asset" }),
            el("th", { scope: "col", className: "num", textContent: "Est. Value" }),
            el("th", { scope: "col", className: "num", textContent: "Debt" }),
            el("th", { scope: "col", className: "num", textContent: "Net Equity" }),
            el("th", { scope: "col", textContent: "Notes" }),
          ),
        ),
        el(
          "tbody",
          {},
          outsideAssets.map((oa) => {
            const val = Number(oa.estimated_value_usd || 0);
            const debt = Number(oa.debt_usd || 0);
            return el(
              "tr",
              {},
              el("td", {}, el("strong", { textContent: oa.name })),
              el("td", { className: "num", textContent: fmtUsd(val) }),
              el("td", { className: "num", textContent: fmtUsd(debt) }),
              el("td", { className: "num strong", textContent: fmtUsd(Math.max(0, val - debt)) }),
              el("td", { textContent: oa.notes || "—" }),
            );
          }),
        ),
      ),
    );
  }
  host.append(dirSection);

  // Section 4: Recent Review Sign-Offs & Physical Binder Signature Lines
  const printLedgerRows = logs.length
    ? logs.slice(0, 8).map((r) =>
        el(
          "tr",
          {},
          el("td", { className: "num", textContent: r.reviewed_at || "" }),
          el("td", {}, el("strong", { textContent: r.decision || "Stayed the Course" })),
          el("td", { className: "num", textContent: fmtUsd(r.total_value_usd) }),
          el("td", { textContent: Number(r.drift_count || 0) > 0 ? `${r.drift_count} out of band` : "Within bands" }),
          el("td", { textContent: r.note || "—" }),
        ),
      )
    : [el("tr", {}, el("td", { colSpan: 5, textContent: "No quarterly sign-offs logged yet." }))];

  host.append(
    el(
      "section",
      { className: "ips-print-section tb-print-keep" },
      el("h2", { className: "ips-print-sec-title", textContent: "4. Recent Review Sign-Off Ledger" }),
      el(
        "table",
        { className: "ips-print-table" },
        el(
          "thead",
          {},
          el(
            "tr",
            {},
            el("th", { scope: "col", textContent: "Date" }),
            el("th", { scope: "col", textContent: "Outcome" }),
            el("th", { scope: "col", className: "num", textContent: "Net Worth" }),
            el("th", { scope: "col", textContent: "Drift" }),
            el("th", { scope: "col", textContent: "Notes" }),
          ),
        ),
        el("tbody", {}, printLedgerRows),
      ),
      el(
        "div",
        { className: "tb-print-cols-2 ips-print-signoff" },
        el("div", { className: "ips-sign-line", textContent: "Investor Signature (Physical Binder Copy)" }),
        el("div", { className: "ips-sign-line", textContent: "Review Date & Next Scheduled Check-In" }),
      ),
    ),
  );
}

/**
 * Isolate and print the dedicated 2-Page IPS & Account Directory Dossier via CORE-1 printSection().
 */
export function printIpsDossier() {
  if (!state.overview) return;
  renderPrintIpsDossier(state.overview);
  const dlg = /** @type {HTMLDialogElement | null} */ ($("review-checkup-dialog"));
  if (dlg?.open) {
    closeDialog(dlg, "");
  }
  printSection("#print-ips-dossier", {
    title: "Investment Policy Statement & Portfolio Dossier",
  });
}

export function wireReviewRitualControls() {
  document.querySelectorAll(".review-decision-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      setReviewDecision(chip.getAttribute("data-decision") || "Stayed the Course");
    });
  });

  $("review-dialog-print-btn")?.addEventListener("click", () => {
    printIpsDossier();
  });

  $("review-signoff-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("review-signoff-submit-btn");
    if (btn) btn.disabled = true;
    try {
      const note = $("review-note-input")?.value?.trim() || "";
      const res = await api("/api/portfolio/mark-reviewed", {
        method: "POST",
        body: {
          decision: state.reviewDecision || "Stayed the Course",
          note,
        },
      });
      if (state.overview) {
        state.overview.policy = res.policy;
        state.overview.review_status = res.review_status;
        if (Array.isArray(res.review_logs)) {
          state.overview.review_logs = res.review_logs;
        }
        actions.renderAllFromOverview();
      }
      const dlg = /** @type {HTMLDialogElement | null} */ ($("review-checkup-dialog"));
      if (dlg?.open) closeDialog(dlg, "signed");
      showToast(`Logged review sign-off (${state.reviewDecision || "Stayed the Course"}).`, { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  });
}
