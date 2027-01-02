/* Tax-bucket placement, asset-location matrix, taxable opportunities, and fixed-income maturity ladder. */

import {
  fmtPct,
  fmtUsd,
  renderTaxBucketsBar,
  renderTreasuryCurveChart,
} from "../../charts.js";
import { api, diffPlainDaysFromToday } from "../api.js";
import {
  $,
  el,
  makeDafPillContent,
  makeRobotIcon,
  setCountBadge,
  taxBucketLabel,
  taxBucketPillClass,
} from "../dom.js";
import { actions, state } from "../state.js";

/**
 * P1 + P3: Tax-Bucket Placement card (clickable bars, Idle Cash breakdown, & Asset-Location Matrix).
 */
export function renderTaxBucketSection(ov) {
  const summaryBtn = $("tax-view-summary-btn");
  const matrixBtn = $("tax-view-matrix-btn");
  const barsHost = $("overview-tax-buckets");
  const idleCashHost = $("overview-idle-cash");
  const matrixHost = $("overview-asset-location");
  const misplacedBadge = $("tax-misplaced-badge");
  if (!barsHost || !matrixHost) return;

  const isMatrix = state.taxView === "matrix";
  const taxCard = $("overview-tax-card");
  taxCard?.classList.toggle("card-span-full", isMatrix);
  taxCard?.parentElement?.classList.toggle("grid-2-stacked", isMatrix);
  summaryBtn?.setAttribute("aria-pressed", isMatrix ? "false" : "true");
  matrixBtn?.setAttribute("aria-pressed", isMatrix ? "true" : "false");

  // 1. Clickable Tax-Bucket stacked bar + legend cards (P1)
  renderTaxBucketsBar(barsHost, ov.tax_buckets, {
    onSelectTaxBucket: (tbKey) => {
      actions.jumpToHoldingsFiltered({ taxBucket: tbKey });
    },
  });

  // 2. Per-Account Idle Cash Summary (P3)
  if (idleCashHost) {
    idleCashHost.replaceChildren();
    const cashByAccount = [];
    for (const acc of ov.accounts || []) {
      const cashUsd = (acc.holdings || [])
        .filter((h) => h.is_cash || h.asset_kind === "cash")
        .reduce((s, h) => s + Number(h.effective_value_usd || 0), 0);
      if (cashUsd >= 1) {
        cashByAccount.push({
          id: acc.id,
          name: acc.name,
          tax_bucket: acc.tax_bucket,
          cash_usd: cashUsd,
          is_tax_adv: acc.tax_bucket !== "taxable",
        });
      }
    }
    const totalCashUsd = cashByAccount.reduce((s, a) => s + a.cash_usd, 0);
    const taxAdvIdleUsd = cashByAccount.filter((a) => a.is_tax_adv).reduce((s, a) => s + a.cash_usd, 0);
    const cashTargetBucket = (ov.leaf_allocations || []).find(
      (b) => b.slug === "cash" || String(b.name || "").toLowerCase().includes("cash"),
    );
    const cashTargetUsd = cashTargetBucket ? Number(cashTargetBucket.target_usd || 0) : 0;
    const excessCashUsd = cashTargetBucket ? totalCashUsd - cashTargetUsd : totalCashUsd;

    if (totalCashUsd >= 1) {
      const cashBox = el(
        "div",
        { className: "idle-cash-box" },
        el(
          "div",
          { className: "row-between" },
          el(
            "div",
            { className: "row-inline" },
            el("strong", { textContent: `Idle Cash: ${fmtUsd(totalCashUsd)}` }),
            cashTargetBucket
              ? el("span", {
                  className: `pill num ${excessCashUsd > 500 ? "pill-warm" : "pill-ok"}`,
                  textContent: `Vs. ${fmtUsd(cashTargetUsd)} Target (${fmtUsd(excessCashUsd, true)})`,
                })
              : null,
            taxAdvIdleUsd >= 250
              ? el("span", {
                  className: "pill pill-warm num",
                  textContent: `${fmtUsd(taxAdvIdleUsd)} Uninvested in Roth/IRA`,
                })
              : null,
          ),
          el(
            "button",
            {
              type: "button",
              className: "btn btn-ai btn-sm ask-advisor-link",
              onClick: () => {
                const breakdown = cashByAccount
                  .map((a) => `${a.name} [${taxBucketLabel(a.tax_bucket)}]: ${fmtUsd(a.cash_usd)}`)
                  .join("; ");
                actions.openAdvisorWithPrompt(
                  `I have ${fmtUsd(totalCashUsd)} in cash across my accounts (${breakdown})${cashTargetBucket ? ` vs my ${fmtUsd(cashTargetUsd)} Cash target` : ""}. Which underweight sleeves should I buy first to eliminate cash drag—especially any uninvested tax-advantaged cash?`,
                );
              },
            },
            makeRobotIcon(14),
            el("span", { textContent: "Deploy Cash" }),
          ),
        ),
        el(
          "div",
          { className: "idle-cash-list" },
          cashByAccount
            .sort((a, b) => b.cash_usd - a.cash_usd)
            .map((a) =>
              el("button", {
                type: "button",
                className: `pill account-pill-btn num ${taxBucketPillClass(a.tax_bucket)}`,
                title: `Click to view cash holdings in ${a.name}`,
                textContent: `${a.name}: ${fmtUsd(a.cash_usd)}`,
                onClick: () => actions.jumpToHoldingsFiltered({ taxBucket: a.tax_bucket, flag: "cash" }),
              }),
            ),
        ),
      );
      idleCashHost.append(cashBox);
      idleCashHost.hidden = isMatrix;
    } else {
      idleCashHost.hidden = true;
    }
  }

  // 3. Asset-Location Matrix (Bucket × Tax Bucket) (P3)
  matrixHost.replaceChildren();
  const taxTotals = Object.fromEntries((ov.tax_buckets || []).map((tb) => [tb.key, Number(tb.value_usd || 0)]));
  const leaves = (ov.leaf_allocations || []).filter((b) => Number(b.actual_usd || 0) > 0 || Number(b.target_pct || 0) > 0);
  const misplacedSleeves = [];

  const tbody = el("tbody");
  for (const b of leaves) {
    const tb = b.tax_breakdown || {};
    const vTax = Number(tb.taxable || 0);
    const vDef = Number(tb.tax_deferred || 0);
    const vFree = Number(tb.tax_free || 0);
    const pref = b.preferred_tax_bucket || "any";
    const actualUsd = Number(b.actual_usd || 0);
    const inPref = pref === "any" ? actualUsd : Number(tb[pref] || 0);
    const misplacedUsd = pref === "any" ? 0 : Math.max(0, actualUsd - inPref);
    const hasPrefCapacity = pref !== "any" && Number(taxTotals[pref] || 0) > 0;
    const isMisplaced =
      pref !== "any" &&
      hasPrefCapacity &&
      actualUsd > 0 &&
      misplacedUsd >= 250 &&
      (misplacedUsd >= 1000 || misplacedUsd / actualUsd >= 0.2);

    if (isMisplaced) {
      misplacedSleeves.push({
        name: b.name,
        preferred: taxBucketLabel(pref),
        misplacedUsd,
        actualUsd,
      });
    }

    const cellClass = (colKey, val) => {
      if (val <= 0) return "num muted";
      if (isMisplaced && colKey !== pref && val >= 250) return "num cell-misplaced";
      return "num";
    };

    const statusEl =
      pref === "any"
        ? el("span", { className: "muted", textContent: "Flexible" })
        : actualUsd <= 0
          ? el("span", { className: "muted", textContent: "Empty" })
          : isMisplaced
            ? el("span", {
                className: "pill pill-warm",
                title: `${fmtUsd(misplacedUsd)} of ${b.name} sits outside preferred ${taxBucketLabel(pref)} accounts`,
                textContent: `${fmtUsd(misplacedUsd)} Off-Location`,
              })
            : el("span", { className: "pill pill-ok", textContent: "Aligned" });

    tbody.append(
      el(
        "tr",
        {},
        el(
          "th",
          { scope: "row" },
          el(
            "div",
            { className: "row-inline", style: { flexWrap: "nowrap" } },
            el("span", { className: "swatch", style: { background: b.color || "var(--accent)" } }),
            el("span", { textContent: b.name }),
          ),
        ),
        el("td", { "data-label": "Preferred" }, pref === "any" ? el("span", { className: "muted", textContent: "Any" }) : el("span", { className: `pill ${taxBucketPillClass(pref)}`, textContent: taxBucketLabel(pref) })),
        el("td", { className: cellClass("taxable", vTax), "data-label": "Taxable", textContent: vTax > 0 ? fmtUsd(vTax) : "—" }),
        el("td", { className: cellClass("tax_deferred", vDef), "data-label": "Tax-Deferred", textContent: vDef > 0 ? fmtUsd(vDef) : "—" }),
        el("td", { className: cellClass("tax_free", vFree), "data-label": "Tax-Free", textContent: vFree > 0 ? fmtUsd(vFree) : "—" }),
        el("td", { "data-label": "Placement" }, statusEl),
      ),
    );
  }

  if (misplacedBadge) {
    setCountBadge(misplacedBadge, misplacedSleeves.length);
    if (misplacedSleeves.length > 0) {
      misplacedBadge.title = `${misplacedSleeves.length} sleeve(s) outside preferred tax bucket`;
    } else {
      misplacedBadge.removeAttribute("title");
    }
  }

  if (!leaves.length) {
    matrixHost.append(el("p", { className: "muted", textContent: "No target buckets configured yet." }));
  } else {
    const hasLegacyCarveout =
      Number(ov.legacy_value_usd || 0) > 0 && ov.legacy_handling_mode === "carve_out";
    if (hasLegacyCarveout) {
      matrixHost.append(
        el("p", {
          className: "muted num asset-location-basis-caption",
          style: { fontSize: "0.78rem", marginBottom: "0.45rem" },
          textContent: `Manageable Core basis (${fmtUsd(ov.core_value_usd)}) — excludes ${fmtUsd(ov.legacy_value_usd)} carved-out Legacy holdings included in Summary.`,
        }),
      );
    }
    matrixHost.append(
      el(
        "div",
        { className: "table-wrapper stackable", tabIndex: 0, role: "region", "aria-label": "Asset-location matrix by bucket and tax bucket" },
        el(
          "table",
          {},
          el(
            "thead",
            {},
            el(
              "tr",
              {},
              el("th", { textContent: "Bucket" }),
              el("th", { textContent: "Preferred" }),
              el("th", { className: "num", textContent: "Taxable" }),
              el("th", { className: "num", textContent: "Tax-Deferred" }),
              el("th", { className: "num", textContent: "Tax-Free" }),
              el("th", { textContent: "Placement" }),
            ),
          ),
          tbody,
        ),
      ),
    );
    if (misplacedSleeves.length > 0) {
      const desc = misplacedSleeves
        .map((m) => `${m.name}: ${fmtUsd(m.misplacedUsd)} outside preferred ${m.preferred}`)
        .join("; ");
      matrixHost.append(
        el(
          "div",
          { className: "row-between", style: { marginTop: "0.5rem" } },
          el("span", { className: "muted", style: { fontSize: "0.8rem" }, textContent: "Highlighted cells hold funds outside their preferred tax bucket." }),
          el(
            "button",
            {
              type: "button",
              className: "btn btn-ai btn-sm ask-advisor-link",
              onClick: () =>
                actions.openAdvisorWithPrompt(
                  `Review my Asset-Location Matrix. These sleeves sit partially outside their preferred tax buckets: ${desc}. Suggest tax-free exchanges inside IRA/Roth or future cash flows to improve asset location without triggering unnecessary capital gains.`,
                ),
            },
            makeRobotIcon(14),
            el("span", { textContent: "Optimize Placement" }),
          ),
        ),
      );
    }
  }

  barsHost.hidden = isMatrix;
  matrixHost.hidden = !isMatrix;
}

/**
 * P2: Taxable Tax-Loss Harvesting & Embedded-Gain / DAF Spotlight Card on Overview.
 */
export function renderTaxOpportunitiesCard(ov) {
  const card = $("overview-tax-opportunities");
  if (!card) return;
  card.replaceChildren();

  const holdings = ov.holdings || [];
  const ltcgRate = Number(ov.policy?.default_ltcg_rate_pct || 15);
  const stcgRate = Number(ov.policy?.default_stcg_rate_pct || 32);

  // Map tickers held in Tax-Deferred or Tax-Free accounts for cross-account IRA/Roth wash-sale checks
  const taxAdvAccountsByTicker = new Map();
  for (const h of holdings) {
    if (h.tax_bucket === "taxable" || h.is_cash) continue;
    const tkr = String(h.ticker || "").trim().toUpperCase();
    if (!tkr) continue;
    if (!taxAdvAccountsByTicker.has(tkr)) taxAdvAccountsByTicker.set(tkr, new Set());
    taxAdvAccountsByTicker.get(tkr).add(h.account_name);
  }

  const lossLots = holdings
    .filter((h) => h.tax_bucket === "taxable" && !h.is_cash && h.unrealized_gain_usd != null && Number(h.unrealized_gain_usd) < -1)
    .map((h) => {
      const lossAbs = Math.abs(Number(h.unrealized_gain_usd));
      const rate = h.has_short_term_lots ? stcgRate : ltcgRate;
      const tkr = String(h.ticker || "").trim().toUpperCase();
      const washAccounts = tkr && taxAdvAccountsByTicker.has(tkr) ? Array.from(taxAdvAccountsByTicker.get(tkr)) : [];
      return {
        ...h,
        lossAbs,
        taxRate: rate,
        estOffsetUsd: lossAbs * (rate / 100),
        washAccounts,
      };
    })
    .sort((a, b) => b.lossAbs - a.lossAbs);

  const dafCandidates = holdings
    .filter(
      (h) =>
        h.tax_bucket === "taxable" &&
        !h.is_cash &&
        !h.has_short_term_lots &&
        h.unrealized_gain_usd != null &&
        Number(h.unrealized_gain_usd) > 100,
    )
    .map((h) => {
      const gain = Number(h.unrealized_gain_usd);
      const val = Number(h.effective_value_usd || 0);
      const embeddedSharePct = val > 0 ? (gain / val) * 100 : 0;
      return {
        ...h,
        gain,
        embeddedSharePct,
        estLtcgAvoidedUsd: gain * (ltcgRate / 100),
      };
    })
    .sort((a, b) => {
      if (Boolean(b.daf_priority) !== Boolean(a.daf_priority)) return b.daf_priority ? 1 : -1;
      const aLeg = a.rebalance_policy === "attrition_only" ? 1 : 0;
      const bLeg = b.rebalance_policy === "attrition_only" ? 1 : 0;
      if (bLeg !== aLeg) return bLeg - aLeg;
      if (Math.abs(b.embeddedSharePct - a.embeddedSharePct) > 5) return b.embeddedSharePct - a.embeddedSharePct;
      return b.gain - a.gain;
    })
    .slice(0, 5);

  if (!lossLots.length && !dafCandidates.length) {
    card.hidden = true;
    return;
  }

  card.hidden = false;
  const totalHarvestableLoss = lossLots.reduce((s, l) => s + l.lossAbs, 0);
  const totalEstTaxOffset = lossLots.reduce((s, l) => s + l.estOffsetUsd, 0);

  const summaryPromptParts = [];
  if (lossLots.length) {
    const topL = lossLots
      .slice(0, 4)
      .map(
        (l) =>
          `${l.ticker || l.name} (${fmtUsd(l.unrealized_gain_usd, true)}, ~${fmtUsd(l.estOffsetUsd)} offset @ ${l.taxRate}%${l.washAccounts.length ? `; WATCH IRA/ROTH WASH-SALE in ${l.washAccounts.join(", ")}` : ""})`,
      )
      .join("; ");
    summaryPromptParts.push(`Tax-Loss Harvesting candidates: ${topL}`);
  }
  if (dafCandidates.length) {
    const topD = dafCandidates
      .slice(0, 4)
      .map((d) => `${d.ticker || d.name} (+${fmtUsd(d.gain)} gain, ${d.embeddedSharePct.toFixed(0)}% embedded, ~${fmtUsd(d.estLtcgAvoidedUsd)} LTCG avoided @ ${ltcgRate}%)`)
      .join("; ");
    summaryPromptParts.push(`Top DAF-gift candidates: ${topD}`);
  }

  const lossPanel = el(
    "div",
    { className: "opp-panel" },
    el(
      "div",
      { className: "row-between" },
      el("strong", { textContent: "Tax-Loss Harvesting Lots" }),
      lossLots.length
        ? el("span", {
            className: "pill pill-ok num",
            textContent: `~${fmtUsd(totalEstTaxOffset)} Est. Tax Offset`,
          })
        : el("span", { className: "muted", style: { fontSize: "0.78rem" }, textContent: "None currently" }),
    ),
  );

  if (!lossLots.length) {
    lossPanel.append(el("p", { className: "muted", style: { fontSize: "0.82rem" }, textContent: "No taxable positions are currently below cost basis." }));
  } else {
    for (const lot of lossLots.slice(0, 5)) {
      lossPanel.append(
        el(
          "div",
          { className: "opp-row" },
          el(
            "div",
            {},
            el(
              "div",
              { className: "row-inline" },
              el("strong", { textContent: lot.ticker || lot.name }),
              el("span", { className: "pill", textContent: lot.has_short_term_lots ? `ST ${lot.taxRate}%` : `LTCG ${lot.taxRate}%` }),
              lot.washAccounts.length
                ? el("span", {
                    className: "pill pill-danger",
                    title: `Also held in ${lot.washAccounts.join(", ")} — selling at a loss and buying/reinvesting within 30 days in an IRA/Roth permanently disallows the loss`,
                    textContent: "IRA/Roth Wash-Sale",
                  })
                : null,
            ),
            el("div", {
              className: "muted",
              style: { fontSize: "0.78rem" },
              textContent: `${lot.account_name} · Value ${fmtUsd(lot.effective_value_usd)}`,
            }),
          ),
          el(
            "div",
            { className: "row-inline" },
            el(
              "div",
              { style: { textAlign: "right" } },
              el("div", { className: "num strong text-danger", textContent: `${fmtUsd(lot.unrealized_gain_usd, true)}${lot.unrealized_gain_pct != null ? ` (${fmtPct(lot.unrealized_gain_pct, true)})` : ""}` }),
              el("div", { className: "muted num", style: { fontSize: "0.76rem" }, textContent: `~${fmtUsd(lot.estOffsetUsd)} tax offset` }),
            ),
            el(
              "button",
              {
                type: "button",
                className: "btn btn-ai btn-sm ask-advisor-link",
                onClick: () =>
                  actions.openAdvisorWithPrompt(
                    `Plan a tax-loss harvest for ${lot.ticker || lot.name} in ${lot.account_name} (value ${fmtUsd(lot.effective_value_usd)}, unrealized loss ${fmtUsd(lot.unrealized_gain_usd, true)}, est. ${fmtUsd(lot.estOffsetUsd)} offset @ ${lot.taxRate}%).${lot.washAccounts.length ? ` Note: I also hold ${lot.ticker} in ${lot.washAccounts.join(", ")}, so check 30-day IRA/Roth wash-sale rules and dividend reinvestment.` : ""} Recommend a clean non-substantially-identical replacement ETF.`,
                  ),
              },
              makeRobotIcon(14),
              el("span", { textContent: "Plan" }),
            ),
          ),
        ),
      );
    }
  }

  const dafPanel = el(
    "div",
    { className: "opp-panel" },
    el(
      "div",
      { className: "row-between" },
      el("strong", { textContent: "Top Embedded-Gain / DAF Candidates" }),
      el("span", { className: "muted num", style: { fontSize: "0.78rem" }, textContent: `Est. @ ${ltcgRate}% LTCG` }),
    ),
  );

  if (!dafCandidates.length) {
    dafPanel.append(el("p", { className: "muted", style: { fontSize: "0.82rem" }, textContent: "No long-term appreciated taxable lots recorded yet." }));
  } else {
    for (const cand of dafCandidates) {
      dafPanel.append(
        el(
          "div",
          { className: "opp-row" },
          el(
            "div",
            {},
            el(
              "div",
              { className: "row-inline" },
              el("strong", { textContent: cand.ticker || cand.name }),
              cand.daf_priority ? el("span", { className: "pill pill-ok" }, ...makeDafPillContent(true)) : null,
              cand.rebalance_policy === "attrition_only" ? el("span", { className: "pill pill-info", textContent: "Legacy" }) : null,
            ),
            el("div", {
              className: "muted",
              style: { fontSize: "0.78rem" },
              textContent: `${cand.account_name} · ${cand.embeddedSharePct.toFixed(0)}% embedded gain`,
            }),
          ),
          el(
            "div",
            { className: "row-inline" },
            el(
              "div",
              { style: { textAlign: "right" } },
              el("div", { className: "num strong text-ok", textContent: fmtUsd(cand.gain, true) }),
              el("div", { className: "muted num", style: { fontSize: "0.76rem" }, textContent: `~${fmtUsd(cand.estLtcgAvoidedUsd)} LTCG avoided` }),
            ),
            el(
              "button",
              {
                type: "button",
                className: "btn btn-ai btn-sm ask-advisor-link",
                onClick: () =>
                  actions.openAdvisorWithPrompt(
                    `Evaluate gifting appreciated shares of ${cand.ticker || cand.name} from ${cand.account_name} to my Donor-Advised Fund (value ${fmtUsd(cand.effective_value_usd)}, unrealized gain ${fmtUsd(cand.gain, true)}, ${cand.embeddedSharePct.toFixed(0)}% embedded gain, ~${fmtUsd(cand.estLtcgAvoidedUsd)} LTCG avoided on full lot @ ${ltcgRate}%). How much should I donate and pair with cash re-entry?`,
                  ),
              },
              makeRobotIcon(14),
              el("span", { textContent: "Plan" }),
            ),
          ),
        ),
      );
    }
  }

  card.append(
    el(
      "div",
      { className: "card-header" },
      el(
        "div",
        {},
        el("h3", { textContent: "Taxable Opportunities: Loss Harvesting & DAF Gifting" }),
        el("p", {
          className: "muted",
          style: { fontSize: "0.83rem", marginTop: "0.18rem" },
          textContent: lossLots.length
            ? `${lossLots.length} taxable loss lot(s) totaling -${fmtUsd(totalHarvestableLoss)} alongside top long-term appreciated DAF candidates.`
            : "Highest embedded-gain long-term taxable lots ranked for charitable DAF gifting.",
        }),
      ),
      el(
        "div",
        { className: "row-inline" },
        lossLots.length
          ? el("button", {
              type: "button",
              className: "btn btn-sm",
              textContent: "Filter Taxable Losses",
              onClick: () => actions.jumpToHoldingsFiltered({ taxBucket: "taxable", flag: "loss" }),
            })
          : null,
        el(
          "button",
          {
            type: "button",
            className: "btn btn-ai btn-sm",
            onClick: () =>
              actions.openAdvisorWithPrompt(
                `Review my Taxable Opportunities and help me build a concrete tax-saving checklist.\n${summaryPromptParts.join("\n")}\nFlag wash-sale traps, pick replacement ETFs for any harvested losses, and recommend optimal DAF gift sizing.`,
              ),
          },
          makeRobotIcon(14),
          el("span", { textContent: "Plan Strategy" }),
        ),
      ),
    ),
    el("div", { className: "grid-2" }, lossPanel, dafPanel),
  );
}

let _treasuryCurvePromise = null;

export async function loadTreasuryCurve(force = false) {
  if (!state.user) return;
  if (_treasuryCurvePromise && !force) return _treasuryCurvePromise;
  state.treasuryCurveLoading = true;
  state.treasuryCurveError = "";
  if (state.overview) renderFixedIncomeCard(state.overview);

  const req = (async () => {
    try {
      const data = await api(`/api/market/treasury-curve${force ? "?force=true" : ""}`);
      state.treasuryCurve = data.curve || { available: false };
    } catch (err) {
      state.treasuryCurveError = err.message || "Unable to load Treasury yield curve.";
      if (!state.treasuryCurve) state.treasuryCurve = { available: false };
    } finally {
      state.treasuryCurveLoading = false;
      _treasuryCurvePromise = null;
      if (state.overview) renderFixedIncomeCard(state.overview);
    }
  })();
  _treasuryCurvePromise = req;
  return req;
}

/**
 * P4: Fixed-Income Maturity Ladder & Live U.S. Treasury Yield Curve Card on Overview.
 */
export function renderFixedIncomeCard(ov) {
  const card = $("overview-fixed-income-card");
  if (!card) return;
  card.replaceChildren();

  const fiHoldings = (ov.holdings || []).filter((h) => {
    if (h.is_cash || h.asset_kind === "bond" || h.asset_kind === "cash" || h.maturity_date || h.is_cusip) return true;
    return (h.splits || []).some((sp) => {
      const nm = String(sp.bucket_name || "").toLowerCase();
      return nm.includes("bond") || nm.includes("treasur") || nm.includes("tips") || nm.includes("cash");
    });
  });

  if (!fiHoldings.length) {
    card.hidden = true;
    return;
  }

  card.hidden = false;
  if (!state.treasuryCurve && !state.treasuryCurveLoading && !state.treasuryCurveError && state.user) {
    void loadTreasuryCurve(false);
  }

  const datedBonds = fiHoldings
    .filter((h) => Boolean(h.maturity_date))
    .map((h) => {
      const daysLeft = diffPlainDaysFromToday(h.maturity_date);
      return {
        ...h,
        daysLeft,
        matYear: String(h.maturity_date).slice(0, 4),
        maturingSoon: daysLeft != null && daysLeft <= 90,
      };
    })
    .sort((a, b) => String(a.maturity_date).localeCompare(String(b.maturity_date)));

  const maturingSoonBonds = datedBonds.filter((b) => b.maturingSoon);
  const undatedFi = fiHoldings.filter((h) => !h.maturity_date);
  const totalFiUsd = fiHoldings.reduce((s, h) => s + Number(h.effective_value_usd || 0), 0);

  const rolloverPrompt = (bonds) => {
    const listStr = bonds
      .map(
        (b) =>
          `${b.ticker || b.name} (${b.name}, ${fmtUsd(b.effective_value_usd)} in ${b.account_name}, matures ${b.maturity_date}${b.coupon_pct != null ? `, ${b.coupon_pct}% coupon` : ""})`,
      )
      .join("; ");
    const curveNote = state.treasuryCurve?.available
      ? ` Current Treasury par yields (${state.treasuryCurve.as_of_date || "latest"}): 2Y ${state.treasuryCurve.nominal_par_yields_pct?.["2Y"] ?? "n/a"}%, 5Y ${state.treasuryCurve.nominal_par_yields_pct?.["5Y"] ?? "n/a"}%, 10Y ${state.treasuryCurve.nominal_par_yields_pct?.["10Y"] ?? "n/a"}%; 5Y TIPS real ${state.treasuryCurve.tips_real_yields_pct?.["5Y"] ?? "n/a"}%.`
      : "";
    return `Plan a maturity rollover for my soon-maturing bond(s): ${listStr}.${curveNote} Compare rolling into a new Treasury rung, TIPS, a bond ETF, or deploying into underweight sleeves based on my target bond allocation and tax buckets.`;
  };

  // Left: U.S. Treasury Yield Curve
  const curveCol = el("div", { style: { display: "flex", flexDirection: "column", gap: "0.45rem", minWidth: "0" } });
  curveCol.append(
    el(
      "div",
      { className: "row-between" },
      el("strong", { textContent: "U.S. Treasury Nominal vs. TIPS Real Curve" }),
      state.treasuryCurve?.as_of_date
        ? el("span", { className: "muted num", style: { fontSize: "0.76rem" }, textContent: `As of ${state.treasuryCurve.as_of_date}` })
        : null,
    ),
  );
  const curveHost = el("div");
  if (state.treasuryCurveLoading && !state.treasuryCurve?.available) {
    curveHost.append(el("p", { className: "muted", style: { fontSize: "0.84rem" }, textContent: "Loading official daily U.S. Treasury yields..." }));
  } else if (state.treasuryCurve?.available) {
    renderTreasuryCurveChart(curveHost, state.treasuryCurve);
  } else {
    curveHost.append(
      el("p", {
        className: "muted",
        style: { fontSize: "0.84rem" },
        textContent: state.treasuryCurveError || "Official Treasury yield curve unavailable right now. Click Refresh Yields to retry.",
      }),
    );
  }
  curveCol.append(curveHost);
  if (state.treasuryCurve?.available) {
    curveCol.append(
      el("span", {
        className: "muted",
        style: { fontSize: "0.74rem" },
        textContent: "Source: U.S. Treasury (home.treasury.gov)",
      }),
    );
  }

  // Right: Bond Maturity Ladder (by Year)
  const ladderCol = el("div", { style: { display: "flex", flexDirection: "column", gap: "0.55rem", minWidth: "0" } });
  ladderCol.append(
    el(
      "div",
      { className: "row-between" },
      el("strong", { textContent: datedBonds.length ? "Individual Bond Maturity Ladder" : "Fixed-Income & Cash Sleeves" }),
      datedBonds.length
        ? el("span", {
            className: "pill num",
            textContent: `${datedBonds.length} Dated ${datedBonds.length === 1 ? "Bond" : "Bonds"} · ${fmtUsd(datedBonds.reduce((s, b) => s + Number(b.effective_value_usd || 0), 0))}`,
          })
        : el("span", { className: "pill num", textContent: `${undatedFi.length} ${undatedFi.length === 1 ? "Holding" : "Holdings"} · ${fmtUsd(totalFiUsd)}` }),
    ),
  );

  if (datedBonds.length > 0) {
    const byYear = new Map();
    for (const b of datedBonds) {
      if (!byYear.has(b.matYear)) {
        byYear.set(b.matYear, { year: b.matYear, totalUsd: 0, count: 0, weightedCpnNum: 0, weightedCpnDen: 0, hasSoon: false });
      }
      const grp = byYear.get(b.matYear);
      const val = Number(b.effective_value_usd || 0);
      grp.totalUsd += val;
      grp.count += 1;
      if (b.coupon_pct != null) {
        grp.weightedCpnNum += Number(b.coupon_pct) * val;
        grp.weightedCpnDen += val;
      }
      if (b.maturingSoon) grp.hasSoon = true;
    }
    const rungs = Array.from(byYear.values()).sort((a, b) => a.year.localeCompare(b.year));
    const maxRungUsd = Math.max(1, ...rungs.map((r) => r.totalUsd));
    const barsWrap = el("div", { className: "maturity-ladder-bars" });
    for (const rung of rungs) {
      const avgCpn = rung.weightedCpnDen > 0 ? rung.weightedCpnNum / rung.weightedCpnDen : null;
      barsWrap.append(
        el(
          "div",
          { className: "maturity-rung" },
          el(
            "div",
            { className: "maturity-rung-year" },
            el("strong", { className: "num", textContent: rung.year }),
            rung.hasSoon ? el("span", { className: "pill pill-warm", textContent: "≤90d" }) : null,
          ),
          el(
            "div",
            { className: "maturity-rung-track" },
            el("div", {
              className: `maturity-rung-fill${rung.hasSoon ? " soon" : ""}`,
              style: { width: `${Math.max(4, Math.min(100, (rung.totalUsd / maxRungUsd) * 100))}%` },
            }),
          ),
          el(
            "div",
            { className: "maturity-rung-meta num" },
            el("strong", { textContent: fmtUsd(rung.totalUsd) }),
            avgCpn != null ? el("span", { className: "muted", style: { fontSize: "0.76rem" }, textContent: `${avgCpn.toFixed(2)}% avg` }) : null,
          ),
        ),
      );
    }
    ladderCol.append(barsWrap);
    if (undatedFi.length > 0) {
      const undatedUsd = undatedFi.reduce((s, h) => s + Number(h.effective_value_usd || 0), 0);
      ladderCol.append(
        el("p", {
          className: "muted num",
          style: { fontSize: "0.78rem" },
          textContent: `Plus ${fmtUsd(undatedUsd)} in bond ETFs / money-market cash (${undatedFi.length} position(s)).`,
        }),
      );
    }
  } else {
    const listWrap = el("div", { style: { display: "flex", flexDirection: "column", gap: "0.35rem" } });
    for (const h of undatedFi.sort((a, b) => Number(b.effective_value_usd || 0) - Number(a.effective_value_usd || 0)).slice(0, 6)) {
      listWrap.append(
        el(
          "div",
          { className: "row-between", style: { fontSize: "0.84rem" } },
          el(
            "div",
            { className: "row-inline" },
            el("strong", { textContent: h.ticker || (h.is_cash ? "CASH" : h.name) }),
            el("span", { className: "muted", style: { fontSize: "0.78rem" }, textContent: h.account_name }),
          ),
          el("span", { className: "num strong", textContent: fmtUsd(h.effective_value_usd) }),
        ),
      );
    }
    ladderCol.append(
      listWrap,
      el("p", {
        className: "muted",
        style: { fontSize: "0.78rem" },
        textContent: "Dated bond CUSIPs automatically populate a yearly maturity ladder.",
      }),
    );
  }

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
          el("h3", { textContent: "Fixed-Income Maturity Ladder & Treasury Curve" }),
          maturingSoonBonds.length > 0
            ? el("span", {
                className: "pill pill-warm num",
                textContent: `${maturingSoonBonds.length} Maturing ≤90d`,
              })
            : null,
        ),
        el("p", {
          className: "muted num",
          style: { fontSize: "0.83rem", marginTop: "0.18rem" },
          textContent: `Total Fixed Income & Cash: ${fmtUsd(totalFiUsd)} across ${fiHoldings.length} position(s).`,
        }),
      ),
      el(
        "div",
        { className: "row-inline" },
        maturingSoonBonds.length > 0
          ? el(
              "button",
              {
                type: "button",
                className: "btn btn-ai btn-sm",
                onClick: () => actions.openAdvisorWithPrompt(rolloverPrompt(maturingSoonBonds)),
              },
              makeRobotIcon(14),
              el("span", { textContent: "Plan Rollover" }),
            )
          : null,
        el("button", {
          type: "button",
          className: "btn btn-sm",
          disabled: state.treasuryCurveLoading,
          textContent: state.treasuryCurveLoading ? "Loading..." : "Refresh Yields",
          onClick: () => void loadTreasuryCurve(true),
        }),
      ),
    ),
    el("div", { className: "grid-2 grid-2-wide" }, curveCol, ladderCol),
  );

  // Dated bonds detail table (when dated individual bonds exist)
  if (datedBonds.length > 0) {
    const tbody = el("tbody");
    for (const b of datedBonds) {
      const statusBadge =
        b.daysLeft != null && b.daysLeft <= 0
          ? el("span", { className: "pill pill-danger", textContent: "Matured" })
          : b.maturingSoon
            ? el("span", { className: "pill pill-warm num", textContent: `Matures in ${b.daysLeft}d` })
            : b.maturity_years != null
              ? el("span", { className: "muted num", textContent: `${Number(b.maturity_years).toFixed(1)} yrs` })
              : el("span", { className: "muted", textContent: "—" });
      tbody.append(
        el(
          "tr",
          {},
          el("th", { scope: "row", className: "num" }, el("strong", { textContent: b.maturity_date })),
          el(
            "td",
            { "data-label": "Bond / CUSIP" },
            el(
              "div",
              {},
              el("div", { className: "strong", textContent: b.ticker || "Bond" }),
              el("div", { className: "muted", style: { fontSize: "0.76rem" }, textContent: b.name }),
            ),
          ),
          el(
            "td",
            { "data-label": "Account" },
            el(
              "span",
              { className: "acct-inline-tag" },
              el("span", { className: `acct-dot ${b.tax_bucket || "taxable"}`, "aria-hidden": "true" }),
              el("span", { textContent: b.account_name }),
            ),
          ),
          el("td", { className: "num", "data-label": "Coupon", textContent: b.coupon_pct != null ? `${Number(b.coupon_pct).toFixed(3).replace(/0+$/, "").replace(/\.$/, "")}%` : "—" }),
          el("td", { className: "num strong", "data-label": "Value", textContent: fmtUsd(b.effective_value_usd) }),
          el("td", { "data-label": "Horizon" }, statusBadge),
          el(
            "td",
            { className: "actions-cell", "data-label": "Action" },
            el(
              "button",
              {
                type: "button",
                className: "btn btn-ai btn-sm ask-advisor-link",
                onClick: () => actions.openAdvisorWithPrompt(rolloverPrompt([b])),
              },
              makeRobotIcon(14),
              el("span", { textContent: b.maturingSoon ? "Rollover" : "Ask" }),
            ),
          ),
        ),
      );
    }
    card.append(
      el(
        "div",
        { className: "table-wrapper stackable compact-table", tabIndex: 0, role: "region", "aria-label": "Dated individual bond holdings" },
        el(
          "table",
          {},
          el(
            "thead",
            {},
            el(
              "tr",
              {},
              el("th", { textContent: "Maturity" }),
              el("th", { textContent: "Bond / CUSIP" }),
              el("th", { textContent: "Account" }),
              el("th", { className: "num", textContent: "Coupon" }),
              el("th", { className: "num", textContent: "Value" }),
              el("th", { textContent: "Horizon" }),
              el("th", { textContent: "" }),
            ),
          ),
          tbody,
        ),
      ),
    );
  }
}
