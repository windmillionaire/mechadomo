/* What-If / Flyer Sizing Lab controls, impact analytics, stress tests, and saved scenario matrix. */

import { createQueryEpoch, focusIfFinePointer } from "toolbox-ui";
import { fmtPct, fmtUsd, renderStressTornado } from "../../charts.js";
import { api } from "../api.js";
import { $, el, guardrailStatusLabel, makeUiIcon, promptAction, showToast, taxBucketLabel } from "../dom.js";
import { actions, state } from "../state.js";

const _whatifEpoch = createQueryEpoch();
let whatifTimer = null;

function isWhatIfCoreBasis() {
  const legacyMode =
    state.overview?.legacy_handling_mode ||
    state.overview?.policy?.legacy_handling_mode ||
    "carve_out";
  return legacyMode === "carve_out";
}

export function populateWhatIfSelectors() {
  const accounts = state.overview?.accounts || [];
  const coreBasis = isWhatIfCoreBasis();
  const holdings = (state.overview?.holdings || []).filter(
    (h) => !h.is_cash && (!coreBasis || h.rebalance_policy !== "attrition_only"),
  );

  const accSel = $("wif-account");
  const prevAcc = accSel.value;
  accSel.replaceChildren();
  for (const a of accounts) {
    const autoNote = a.is_auto_rebalancing ? " · Auto-Rebalancing" : "";
    accSel.append(el("option", { value: a.id, textContent: `${a.name} (${taxBucketLabel(a.tax_bucket)}${autoNote})` }));
  }
  if (prevAcc && accounts.some((a) => a.id === prevAcc)) accSel.value = prevAcc;
  else {
    const manualRoth = accounts.find((a) => a.tax_bucket === "tax_free" && !a.is_auto_rebalancing);
    const manualAny = accounts.find((a) => !a.is_auto_rebalancing);
    const roth = accounts.find((a) => a.tax_bucket === "tax_free");
    const chosen = manualRoth || manualAny || roth;
    if (chosen) accSel.value = chosen.id;
  }

  const trimSel = $("wif-trim-holding");
  const prevTrim = trimSel.value;
  trimSel.replaceChildren();
  for (const h of holdings) {
    trimSel.append(
      el("option", {
        value: h.id,
        textContent: `${h.ticker || h.name} in ${h.account_name} (${fmtUsd(h.effective_value_usd)})`,
      }),
    );
  }
  if (prevTrim && holdings.some((h) => h.id === prevTrim)) trimSel.value = prevTrim;
  updateWhatIfSliderBounds();
}

function updateWhatIfSliderBounds() {
  const mode = $("wif-sizing-mode").value;
  const slider = $("wif-slider");
  const numIn = $("wif-size-input");
  const useCore = isWhatIfCoreBasis() && (state.overview?.core_value_usd || 0) > 0;
  const total = (useCore ? state.overview?.core_value_usd : state.overview?.total_value_usd) || 100000;
  if (mode === "usd") {
    const maxUsd = Math.max(5000, Math.round((total * 0.1) / 500) * 500);
    slider.min = "250";
    slider.max = String(maxUsd);
    slider.step = "250";
    if (parseFloat(slider.value) < 100) {
      slider.value = String(Math.round((total * 0.015) / 250) * 250 || 1500);
      numIn.value = slider.value;
    }
  } else if (mode === "pct_flyer_sleeve") {
    slider.min = "5";
    slider.max = "150";
    slider.step = "5";
    if (parseFloat(slider.value) > 150 || parseFloat(slider.value) < 5) {
      slider.value = "35";
      numIn.value = "35";
    }
  } else {
    slider.min = "0.25";
    slider.max = "10";
    slider.step = "0.25";
    if (parseFloat(slider.value) > 10) {
      slider.value = "1.5";
      numIn.value = "1.5";
    }
  }
  updateWhatIfReadout();
}

function updateWhatIfReadout() {
  const mode = $("wif-sizing-mode").value;
  const v = parseFloat($("wif-size-input").value) || 0;
  const hasLeg = (state.overview?.legacy_value_usd || 0) > 0;
  const basisLabel = isWhatIfCoreBasis() && hasLeg ? "Core" : "Portfolio";
  $("wif-slider-readout").textContent =
    mode === "usd" ? fmtUsd(v) : mode === "pct_flyer_sleeve" ? `${v}% of Flyer Cap` : `${v}% of ${basisLabel}`;
}

function scheduleWhatIf(refreshMarket = false) {
  clearTimeout(whatifTimer);
  whatifTimer = setTimeout(() => runWhatIfAnalysis(refreshMarket), 180);
}

export function wireWhatIfControls() {
  $("wif-funding").addEventListener("change", () => {
    $("wif-trim-wrap").hidden = $("wif-funding").value !== "trim_holding";
    scheduleWhatIf(false);
  });
  $("wif-account").addEventListener("change", () => scheduleWhatIf(false));
  $("wif-trim-holding").addEventListener("change", () => scheduleWhatIf(false));
  $("wif-sizing-mode").addEventListener("change", () => {
    updateWhatIfSliderBounds();
    scheduleWhatIf(false);
  });
  $("wif-slider").addEventListener("input", () => {
    $("wif-size-input").value = $("wif-slider").value;
    updateWhatIfReadout();
    scheduleWhatIf(false);
  });
  $("wif-size-input").addEventListener("input", () => {
    $("wif-slider").value = $("wif-size-input").value;
    updateWhatIfReadout();
    scheduleWhatIf(false);
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-wif-preset]")).forEach((btn) => {
    btn.addEventListener("click", () => {
      $("wif-sizing-mode").value = "pct_portfolio";
      updateWhatIfSliderBounds();
      const raw = btn.dataset.wifPreset;
      const pct = raw === "policy" ? Number(state.overview?.policy?.max_single_stock_pct || 2.5) : parseFloat(raw);
      $("wif-slider").value = String(pct);
      $("wif-size-input").value = String(pct);
      updateWhatIfReadout();
      runWhatIfAnalysis(false);
    });
  });

  $("wif-ticker").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      runWhatIfAnalysis(true);
    }
  });
  $("wif-analyze-btn").addEventListener("click", () => runWhatIfAnalysis(true));

  $("whatif-save-btn").addEventListener("click", async () => {
    if (!state.whatifResult) {
      await runWhatIfAnalysis(false);
    }
    try {
      const sym = $("wif-ticker").value.trim().toUpperCase();
      await api("/api/whatif/scenarios", {
        method: "POST",
        body: {
          name: `${sym} (${$("wif-slider-readout").textContent})`,
          ticker: sym,
          funding_source: $("wif-funding").value,
          target_account_id: $("wif-account").value,
          trim_holding_id: $("wif-trim-holding").value,
          sizing_mode: $("wif-sizing-mode").value,
          sizing_value: parseFloat($("wif-size-input").value) || 0,
          notes: ($("wif-notes")?.value || "").trim(),
          last_result: state.whatifResult || {},
        },
      });
      await refreshWhatIfScenarios();
      showToast(`Saved ${sym} scenario.`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("whatif-promote-btn").addEventListener("click", async () => {
    if (!state.whatifResult) await runWhatIfAnalysis(false);
    const r = state.whatifResult;
    if (!r || r.trade_usd <= 0) {
      showToast("Analyze a non-zero position size first.", true);
      return;
    }
    try {
      const data = await api("/api/whatif/promote-to-plan", {
        method: "POST",
        body: {
          plan_id: state.selectedPlanId || "",
          ticker: r.ticker,
          funding_source: r.funding_source,
          target_account_id: r.target_account?.id || $("wif-account").value,
          trim_holding_id: $("wif-trim-holding").value,
          trade_usd: r.trade_usd,
          est_shares: r.est_shares,
          est_price_usd: r.quote_price,
          rationale: `What-If Lab: ${r.trade_pct_portfolio}% flyer in ${r.ticker} (${r.funding_note})`,
          tax_note: r.funding_note,
          est_funding_tax_usd: r.est_funding_tax_usd,
          pricing_mode: state.pricingMode,
        },
      });
      state.selectedPlanId = data.plan.id;
      await actions.refreshRebalancePlans();
      showToast(`Added ${r.ticker} (${fmtUsd(r.trade_usd)}) to your Action To-Do List.`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("whatif-discuss-btn").addEventListener("click", () => {
    const sym = $("wif-ticker").value.trim().toUpperCase() || "this stock";
    actions.setAdvisorOpen(true);
    $("advisor-input").value =
      `I'm looking at taking a ${$("wif-slider-readout").textContent} flyer on ${sym} in the What-If Lab. Based on my live scenario metrics (overlap, volatility, drawdowns, and policy caps), how should I size it, which account (Roth vs Taxable) makes more sense, and what risks am I overlooking?`;
    focusIfFinePointer($("advisor-input"));
  });

  $("whatif-compare-advisor-btn")?.addEventListener("click", () => {
    if (!state.whatifScenarios.length) return;
    const lines = state.whatifScenarios.slice(0, 8).map((sc) => {
      const res = sc.last_result || {};
      const rm = res.risk_metrics || {};
      const stress50 = (res.stress_tests || []).find((s) => Number(s.move_pct) === -50);
      const grStatus = summarizeGuardrailsStatus(res.guardrails).label;
      const noteStr = String(sc.notes || "").trim() ? ` · Notes: ${String(sc.notes).trim()}` : "";
      return `- ${sc.name} (${sc.ticker}, ${whatifFundingLabel(sc.funding_source)}${res.target_account?.name ? `, ${res.target_account.name}` : ""}): Size ${res.trade_usd != null ? fmtUsd(res.trade_usd) : sc.sizing_value}, Effective ${res.overlap?.total_effective_pct != null ? fmtPct(res.overlap.total_effective_pct, false, 2) : "n/a"}, Vol Δ ${rm.available ? fmtPct(rm.portfolio_vol_delta_pct, true, 2) : "n/a"}, Corr ${rm.correlation_to_portfolio != null ? Number(rm.correlation_to_portfolio).toFixed(2) : "n/a"}, -50% Stress ${stress50 ? fmtUsd(stress50.flyer_delta_usd, true) : "n/a"}, Guardrails: ${grStatus}${noteStr}`;
    });
    actions.openAdvisorWithPrompt(
      `Compare my saved What-If flyer scenarios side-by-side and tell me which one (if any) offers the cleanest risk/reward, tax placement, and lowest hidden overlap:\n${lines.join("\n")}`,
    );
  });
}

function whatifFundingLabel(src) {
  return (
    {
      new_cash: "New Cash",
      account_cash: "Account Cash",
      trim_holding: "Trim Holding",
    }[src] || src || "—"
  );
}

function summarizeGuardrailsStatus(guardrails) {
  if (!Array.isArray(guardrails) || !guardrails.length) return { cls: "", label: "—" };
  if (guardrails.some((g) => g.status === "breach")) return { cls: "pill-danger", label: "Breach" };
  if (guardrails.some((g) => g.status === "warn")) return { cls: "pill-warm", label: "Warn" };
  return { cls: "pill-ok", label: "Pass" };
}

export async function runWhatIfAnalysis(refreshMarket = true) {
  const ticker = $("wif-ticker").value.trim().toUpperCase();
  if (!ticker) return;
  const token = _whatifEpoch.next();
  const btn = $("wif-analyze-btn");
  const btnLabel = btn?.querySelector("span");
  if (refreshMarket) {
    btn.disabled = true;
    if (btnLabel) btnLabel.textContent = "Fetching...";
    else btn.textContent = "Fetching...";
  }
  try {
    const data = await api("/api/whatif/analyze", {
      method: "POST",
      signal: token.signal,
      body: {
        ticker,
        funding_source: $("wif-funding").value,
        target_account_id: $("wif-account").value,
        trim_holding_id: $("wif-trim-holding").value,
        sizing_mode: $("wif-sizing-mode").value,
        sizing_value: parseFloat($("wif-size-input").value) || 0,
        pricing_mode: state.pricingMode,
        refresh_market: refreshMarket,
      },
    });
    if (!token.isCurrent()) return;
    state.whatifResult = data.result;
    actions.syncAdvisorQuickPrompts();
    renderWhatIfResults();
  } catch (err) {
    if (!token.isCurrent() || err?.name === "AbortError") return;
    showToast(err.message, true);
  } finally {
    if (token.isCurrent()) {
      btn.disabled = false;
      if (btnLabel) btnLabel.textContent = "Analyze Ticker";
      else btn.textContent = "Analyze Ticker";
    }
  }
}

export function renderWhatIfResults() {
  const area = $("whatif-results-area");
  area.replaceChildren();
  const r = state.whatifResult;
  if (!r) return;

  $("wif-funding-note").textContent = r.funding_note || "";

  // Top KPI Strip
  area.append(
    el(
      "div",
      { className: "kpi-grid" },
      el(
        "div",
        { className: "kpi-card" },
        el("span", { className: "kpi-label", textContent: `${r.ticker} Flyer Size${r.has_legacy_carveout ? " (Core Basis)" : ""}` }),
        el("span", { className: "kpi-val num", textContent: `${fmtUsd(r.trade_usd)} (${fmtPct(r.trade_pct_portfolio, false, 2)})` }),
        el("span", {
          className: "kpi-sub",
          textContent:
            (r.est_shares != null ? `~${r.est_shares.toFixed(2)} shares @ ${fmtUsd(r.quote_price)}` : r.name) +
            (r.has_legacy_carveout ? ` · ${fmtPct(r.trade_pct_total_net_worth, false, 2)} of Total Net Worth` : ""),
        }),
      ),
      el(
        "div",
        { className: "kpi-card" },
        el("span", { className: "kpi-label", textContent: "Total Effective Exposure" }),
        el("span", { className: "kpi-val num", textContent: `${fmtUsd(r.overlap.total_effective_usd)} (${fmtPct(r.overlap.total_effective_pct, false, 2)})` }),
        el("span", {
          className: "kpi-sub",
          textContent: `Direct ${fmtUsd(r.overlap.direct_existing_usd + r.trade_usd)} + Indirect ETFs ${fmtUsd(r.overlap.indirect_etf_usd)}`,
        }),
      ),
      el(
        "div",
        { className: "kpi-card" },
        el("span", { className: "kpi-label", textContent: "Policy-Compliant Max Room" }),
        el("span", { className: "kpi-val num text-ok", textContent: `${fmtUsd(r.recommended_max_usd)} (${fmtPct(r.recommended_max_pct, false, 2)})` }),
        el("span", { className: "kpi-sub", textContent: "Fits inside both Single-Stock & Flyers caps" }),
      ),
      el(
        "div",
        { className: "kpi-card" },
        el("span", { className: "kpi-label", textContent: "Portfolio Volatility Impact" }),
        el("span", {
          className: "kpi-val num",
          textContent: r.risk_metrics.available
            ? `${fmtPct(r.risk_metrics.portfolio_vol_before_pct)} → ${fmtPct(r.risk_metrics.portfolio_vol_after_pct)}`
            : r.risk_metrics.candidate_annual_vol_pct != null
              ? `${r.ticker} Vol ${fmtPct(r.risk_metrics.candidate_annual_vol_pct)}`
              : "Click Analyze Ticker",
        }),
        el("span", {
          className: "kpi-sub",
          textContent: r.risk_metrics.available
            ? `Delta ${fmtPct(r.risk_metrics.portfolio_vol_delta_pct, true, 2)} · Corr ${r.risk_metrics.correlation_to_portfolio ?? "—"} · Beta ${r.risk_metrics.candidate_beta ?? "—"}`
            : r.risk_metrics.note,
        }),
      ),
    ),
  );

  // Guardrails
  area.append(
    el(
      "div",
      { className: "card" },
      el("h3", { textContent: "Policy Guardrail Checks" }),
      el(
        "div",
        { className: "grid-3" },
        (r.guardrails || []).map((g) => {
          const pillCls = g.status === "breach" ? "pill-danger" : g.status === "warn" ? "pill-warm" : "pill-ok";
          return el(
            "div",
            { className: "guardrail-card" },
            el("div", { className: "row-between" }, el("strong", { textContent: g.label }), el("span", { className: `pill ${pillCls}`, textContent: guardrailStatusLabel(g.status) })),
            el("span", { className: "muted num", textContent: g.detail }),
          );
        }),
      ),
    ),
  );

  // P5: Before / After Allocation Impact Table
  if (Array.isArray(r.allocation_impact) && r.allocation_impact.length > 0) {
    const absBand = Number(state.overview?.policy?.drift_abs_threshold_pct || 3.0);
    const relBand = Number(state.overview?.policy?.drift_rel_threshold_pct || 25.0);
    area.append(
      el(
        "div",
        { className: "card" },
        el(
          "div",
          { className: "row-between" },
          el("h3", { textContent: "Before vs. After Bucket Allocation Impact" }),
          el("span", { className: "muted num", style: { fontSize: "0.8rem" }, textContent: `Post-trade basis: ${fmtUsd(r.post_total_usd)}` }),
        ),
        el(
          "div",
          { className: "table-wrapper stackable", tabIndex: 0, role: "region", "aria-label": "Before and after bucket allocation impact" },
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
                el("th", { className: "num", textContent: "Target %" }),
                el("th", { className: "num", textContent: "Before %" }),
                el("th", { className: "num", textContent: "After %" }),
                el("th", { className: "num", textContent: "Delta" }),
                el("th", { className: "num", textContent: "Post-Trade Drift" }),
              ),
            ),
            el(
              "tbody",
              {},
              r.allocation_impact.map((row) => {
                const delta = Number(row.delta_pct || 0);
                const drift = Number(row.after_drift_pct || 0);
                const tgt = Number(row.target_pct || 0);
                const relDrift = tgt > 0 ? (Math.abs(drift) / tgt) * 100 : 0;
                const breached = Math.abs(drift) >= absBand || (tgt > 0 && relDrift >= relBand);
                const driftPillCls = breached ? (drift > 0 ? "pill-warm" : "pill-info") : "pill-ok";
                return el(
                  "tr",
                  {},
                  el(
                    "th",
                    { scope: "row" },
                    el(
                      "div",
                      { className: "row-inline", style: { flexWrap: "nowrap" } },
                      el("span", { className: "swatch", style: { background: row.color || "var(--accent)" } }),
                      el("span", { textContent: row.name }),
                      row.is_flyer_sleeve ? el("span", { className: "pill pill-warm", textContent: "Flyer" }) : null,
                    ),
                  ),
                  el("td", { className: "num muted", "data-label": "Target %", textContent: fmtPct(tgt) }),
                  el("td", { className: "num", "data-label": "Before %", textContent: fmtPct(row.before_pct, false, 2) }),
                  el("td", { className: "num strong", "data-label": "After %", textContent: fmtPct(row.after_pct, false, 2) }),
                  el("td", {
                    className: `num ${Math.abs(delta) < 0.005 ? "muted" : delta > 0 ? "text-ok" : "text-warm"}`,
                    "data-label": "Delta",
                    textContent: Math.abs(delta) < 0.005 ? "0.00%" : fmtPct(delta, true, 2),
                  }),
                  el(
                    "td",
                    { className: "num", "data-label": "Post-Trade Drift" },
                    el("span", { className: `pill num ${driftPillCls}`, textContent: fmtPct(drift, true, 2) }),
                  ),
                );
              }),
            ),
          ),
        ),
      ),
    );
  }

  // Overlap + Stress Tests side by side
  const overlapCard = el(
    "div",
    { className: "card" },
    el("h3", { textContent: `Hidden ETF & Sector Overlap (${r.ticker})` }),
    el("p", {
      className: "muted",
      textContent: r.sector
        ? `${r.name} · ${r.sector}${r.industry ? ` (${r.industry})` : ""} — Sector weight moves ${fmtPct(r.overlap.sector_before_pct)} → ${fmtPct(r.overlap.sector_after_pct)}.`
        : `${r.name}`,
    }),
  );
  if ((r.overlap.indirect_sources || []).length > 0) {
    overlapCard.append(
      el(
        "div",
        { className: "table-wrapper compact-table", tabIndex: 0, role: "region", "aria-label": "Indirect ETF overlap" },
        el(
          "table",
          {},
          el("thead", {}, el("tr", {}, el("th", { textContent: "Existing Fund" }), el("th", { textContent: "Account" }), el("th", { className: "num", textContent: `${r.ticker} Weight` }), el("th", { className: "num", textContent: "Indirect $" }))),
          el(
            "tbody",
            {},
            r.overlap.indirect_sources.map((src) =>
              el(
                "tr",
                {},
                el("td", { className: "strong", textContent: src.fund_ticker }),
                el("td", { textContent: src.account_name }),
                el("td", { className: "num", textContent: fmtPct(src.fund_weight_pct, false, 2) }),
                el("td", { className: "num strong", textContent: fmtUsd(src.indirect_usd) }),
              ),
            ),
          ),
        ),
      ),
    );
  } else {
    overlapCard.append(el("p", { className: "muted", textContent: `No significant indirect ${r.ticker} overlap detected in your existing ETFs.` }));
  }
  overlapCard.append(el("div", { className: "callout info" }, el("strong", { textContent: "Account Placement Trade-off" }), el("span", { textContent: r.account_placement_tip })));

  const stressCard = el("div", { className: "card" }, el("h3", { textContent: `Concrete Stress Test (${r.ticker} Flyer)` }));
  const tornadoHost = el("div");
  renderStressTornado(tornadoHost, r.stress_tests);
  stressCard.append(tornadoHost);
  if (r.risk_metrics.candidate_max_drawdown_pct != null) {
    stressCard.append(
      el("p", {
        className: "muted",
        style: { fontSize: "0.84rem" },
        textContent: `3-year historical volatility: ${fmtPct(r.risk_metrics.candidate_annual_vol_pct)} · 3-year max peak-to-trough drawdown: ${fmtPct(r.risk_metrics.candidate_max_drawdown_pct)}.`,
      }),
    );
  }

  area.append(el("div", { className: "grid-2 grid-2-wide" }, overlapCard, stressCard));

  // Sizing Comparison Ladder
  area.append(
    el(
      "div",
      { className: "card" },
      el("h3", { textContent: "Sizing Comparison Ladder" }),
      el(
        "div",
        { className: "table-wrapper stackable compact-table", tabIndex: 0, role: "region", "aria-label": "Position sizing ladder" },
        el(
          "table",
          {},
          el(
            "thead",
            {},
            el(
              "tr",
              {},
              el("th", { className: "num", textContent: "% Portfolio" }),
              el("th", { className: "num", textContent: "Dollar Size" }),
              el("th", { className: "num", textContent: "Est. Shares" }),
              el("th", { className: "num", textContent: "If Drops -50%" }),
              el("th", { className: "num", textContent: "If Doubles (+100%)" }),
              el("th", { textContent: "Policy Check" }),
            ),
          ),
          el(
            "tbody",
            {},
            (r.sizing_ladder || []).map((row) =>
              el(
                "tr",
                {},
                el("th", { scope: "row", className: "num strong", textContent: `${fmtPct(row.pct_of_portfolio, false, 2)} Portfolio` }),
                el("td", { className: "num", "data-label": "Dollar Size", textContent: fmtUsd(row.amount_usd) }),
                el("td", { className: "num muted", "data-label": "Est. Shares", textContent: row.est_shares != null ? row.est_shares.toFixed(1) : "—" }),
                el("td", { className: "num text-danger", "data-label": "If Drops -50%", textContent: fmtUsd(row.down_50_usd, true) }),
                el("td", { className: "num text-ok", "data-label": "If Doubles (+100%)", textContent: fmtUsd(row.up_100_usd, true) }),
                el("td", { "data-label": "Policy Check" }, el("span", { className: `pill ${row.policy_status === "pass" ? "pill-ok" : "pill-danger"}`, textContent: row.policy_status === "pass" ? "Within Caps" : "Breaches Cap" })),
              ),
            ),
          ),
        ),
      ),
    ),
  );
}

export async function refreshWhatIfScenarios() {
  const data = await api("/api/whatif/scenarios");
  state.whatifScenarios = data.scenarios || [];
  actions.syncAdvisorQuickPrompts();
  const card = $("whatif-saved-card");
  const list = $("whatif-saved-list");
  const compareBtn = $("whatif-compare-advisor-btn");
  list.replaceChildren();
  if (!state.whatifScenarios.length) {
    card.hidden = true;
    if (compareBtn) compareBtn.hidden = true;
    return;
  }
  card.hidden = false;
  if (compareBtn) compareBtn.hidden = state.whatifScenarios.length < 1;

  const accountsById = new Map((state.overview?.accounts || []).map((a) => [a.id, a]));
  const tbody = el("tbody");

  for (const sc of state.whatifScenarios) {
    const res = sc.last_result || {};
    const rm = res.risk_metrics || {};
    const overlap = res.overlap || {};
    const stress50 = (res.stress_tests || []).find((s) => Number(s.move_pct) === -50);
    const grMeta = summarizeGuardrailsStatus(res.guardrails);
    const acctObj = res.target_account || accountsById.get(sc.target_account_id) || null;
    const acctTag = acctObj ? `${acctObj.name} (${taxBucketLabel(acctObj.tax_bucket)})` : "";

    tbody.append(
      el(
        "tr",
        {},
        el(
          "th",
          { scope: "row" },
          el("div", { className: "strong", textContent: sc.name }),
          el("div", {
            className: "muted",
            style: { fontSize: "0.76rem", fontWeight: 400 },
            textContent: `${sc.ticker} · ${whatifFundingLabel(sc.funding_source)}${acctTag ? ` · ${acctTag}` : ""}`,
          }),
          String(sc.notes || "").trim()
            ? el("div", { className: "entity-note", textContent: String(sc.notes).trim() })
            : null,
        ),
        el(
          "td",
          { className: "num", "data-label": "Size ($ / %)" },
          res.trade_usd != null
            ? el(
                "div",
                {},
                el("div", { className: "strong", textContent: fmtUsd(res.trade_usd) }),
                res.trade_pct_portfolio != null
                  ? el("div", { className: "muted", style: { fontSize: "0.75rem" }, textContent: fmtPct(res.trade_pct_portfolio, false, 2) })
                  : null,
              )
            : el("span", { className: "muted", textContent: `${sc.sizing_value ?? "—"}` }),
        ),
        el(
          "td",
          { className: "num", "data-label": "Effective % (w/ ETFs)" },
          overlap.total_effective_pct != null
            ? el(
                "div",
                {},
                el("div", { className: "strong", textContent: fmtPct(overlap.total_effective_pct, false, 2) }),
                Number(overlap.indirect_etf_usd || 0) > 0
                  ? el("div", { className: "muted", style: { fontSize: "0.75rem" }, textContent: `+${fmtUsd(overlap.indirect_etf_usd)} ETFs` })
                  : null,
              )
            : el("span", { className: "muted", textContent: "—" }),
        ),
        el("td", {
          className: `num ${rm.available ? (Number(rm.portfolio_vol_delta_pct || 0) > 0.25 ? "text-warm" : "") : "muted"}`,
          "data-label": "Vol Δ",
          textContent: rm.available ? fmtPct(rm.portfolio_vol_delta_pct, true, 2) : "—",
        }),
        el("td", {
          className: "num",
          "data-label": "Corr",
          textContent: rm.correlation_to_portfolio != null ? Number(rm.correlation_to_portfolio).toFixed(2) : "—",
        }),
        el("td", {
          className: `num ${stress50 ? "text-danger strong" : "muted"}`,
          "data-label": "-50% Stress $",
          textContent: stress50 ? fmtUsd(stress50.flyer_delta_usd, true) : "—",
        }),
        el(
          "td",
          { "data-label": "Guardrails" },
          grMeta.cls ? el("span", { className: `pill ${grMeta.cls}`, textContent: grMeta.label }) : el("span", { className: "muted", textContent: grMeta.label }),
        ),
        el(
          "td",
          { className: "actions-cell", "data-label": "Actions" },
          el(
            "div",
            { className: "row-inline", style: { justifyContent: "flex-end", flexWrap: "nowrap" } },
            el("button", {
              type: "button",
              className: "btn btn-sm",
              textContent: "Load",
              onClick: () => {
                $("wif-ticker").value = sc.ticker;
                $("wif-funding").value = sc.funding_source;
                $("wif-trim-wrap").hidden = sc.funding_source !== "trim_holding";
                if (sc.target_account_id) $("wif-account").value = sc.target_account_id;
                if (sc.trim_holding_id) $("wif-trim-holding").value = sc.trim_holding_id;
                $("wif-sizing-mode").value = sc.sizing_mode;
                updateWhatIfSliderBounds();
                $("wif-slider").value = String(sc.sizing_value);
                $("wif-size-input").value = String(sc.sizing_value);
                if ($("wif-notes")) $("wif-notes").value = sc.notes || "";
                updateWhatIfReadout();
                runWhatIfAnalysis(false);
              },
            }),
            el("button", {
              type: "button",
              className: "btn btn-ghost btn-sm",
              textContent: sc.notes ? "Edit Note" : "Note",
              "aria-label": `Edit note for ${sc.name}`,
              onClick: async () => {
                const nextNote = await promptAction({
                  title: `Note — ${sc.name}`,
                  label: "Scenario Thesis / Notes",
                  placeholder: "Thesis, trigger, exit plan…",
                  defaultValue: sc.notes || "",
                  confirmLabel: "Save Note",
                });
                if (nextNote === null) return;
                try {
                  const trimmed = nextNote.trim();
                  await api(`/api/whatif/scenarios/${sc.id}`, {
                    method: "PATCH",
                    body: { notes: trimmed },
                  });
                  const wifNotesEl = $("wif-notes");
                  if (
                    wifNotesEl &&
                    $("wif-ticker")?.value.trim().toUpperCase() === sc.ticker &&
                    wifNotesEl.value.trim() === String(sc.notes || "").trim()
                  ) {
                    wifNotesEl.value = trimmed;
                  }
                  await refreshWhatIfScenarios();
                  showToast(trimmed ? "Saved scenario note." : "Cleared scenario note.");
                } catch (err) {
                  showToast(err.message, true);
                }
              },
            }),
            el(
              "button",
              {
                type: "button",
                className: "btn-icon btn-icon-danger",
                "aria-label": `Delete scenario ${sc.name}`,
                onClick: async () => {
                  const backup = {
                    name: sc.name,
                    ticker: sc.ticker,
                    funding_source: sc.funding_source,
                    target_account_id: sc.target_account_id || "",
                    trim_holding_id: sc.trim_holding_id || "",
                    sizing_mode: sc.sizing_mode || "pct_portfolio",
                    sizing_value: Number(sc.sizing_value || 1.5),
                    notes: sc.notes || "",
                    last_result: sc.last_result || {},
                  };
                  try {
                    await api(`/api/whatif/scenarios/${sc.id}`, { method: "DELETE" });
                    await refreshWhatIfScenarios();
                    showToast(`Deleted scenario "${sc.name}"`, {
                      tone: "warm",
                      durationMs: 5000,
                      onUndo: async () => {
                        await api("/api/whatif/scenarios", { method: "POST", body: backup });
                        await refreshWhatIfScenarios();
                        showToast(`Restored scenario "${sc.name}".`, { tone: "ok" });
                      },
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

  list.append(
    el(
      "div",
      { className: "table-wrapper stackable compact-table", tabIndex: 0, role: "region", "aria-label": "Saved What-If scenarios comparison matrix" },
      el(
        "table",
        {},
        el(
          "thead",
          {},
          el(
            "tr",
            {},
            el("th", { textContent: "Scenario" }),
            el("th", { className: "num", textContent: "Size" }),
            el("th", { className: "num", textContent: "Eff. % (ETFs)" }),
            el("th", { className: "num", textContent: "Vol Δ" }),
            el("th", { className: "num", textContent: "Corr" }),
            el("th", { className: "num", textContent: "-50% Stress" }),
            el("th", { textContent: "Guardrails" }),
            el("th", { textContent: "" }),
          ),
        ),
        tbody,
      ),
    ),
  );
}
