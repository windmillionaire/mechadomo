/* Deterministic Cash-Flow & Tax-Aware Rebalance Worksheet (PORTFOLIO-1) + Persistent Execution Checklists. */

import {
  closeDialog,
  createCardActions,
  createQueryEpoch,
  focusIfFinePointer,
  openDialog,
  scrollIntoViewSafe,
  tbIcon,
  wireCopyButtons,
} from "toolbox-ui";
import { fmtPct, fmtUsd } from "../../charts.js";
import { api } from "../api.js";
import {
  $,
  confirmAction,
  el,
  promptAction,
  setCountBadge,
  showToast,
  taxBucketLabel,
  taxBucketPillClass,
} from "../dom.js";
import { actions, state } from "../state.js";

const _wsEpoch = createQueryEpoch();
let _wsDebounceTimer = 0;

function formatOrderCopyText(act) {
  const verb = act.action === "buy" ? "BUY" : act.action === "donate_daf" ? "DONATE DAF" : "SELL";
  const acct = act.account_name ? ` — ${act.account_name}` : "";
  const sh = act.est_shares != null ? ` (~${Number(act.est_shares).toFixed(2)} sh)` : "";
  return `${verb} ${act.ticker} ${fmtUsd(act.amount_usd)}${sh}${acct}`;
}

function makeOrderCopyChip(act, { detailed = false } = {}) {
  const copyStr = formatOrderCopyText(act);
  const shortVerb = act.action === "buy" ? "BUY" : act.action === "donate_daf" ? "DAF" : "SELL";
  const shortCode = `${shortVerb} ${act.ticker}`;
  return el(
    "button",
    {
      type: "button",
      className: detailed ? "tb-copy-chip draft-order-copy-btn" : "tb-copy-chip",
      dataset: { copy: copyStr, copyLabel: shortCode },
      title: `Copy order ticket: ${copyStr}`,
      "aria-label": `Copy order ticket ${shortCode} ${fmtUsd(act.amount_usd)}`,
    },
    tbIcon("copy", "sm"),
    detailed
      ? el(
          "span",
          { className: "draft-order-copy-label" },
          el("span", { className: "draft-order-copy-prefix", textContent: "Copy ticket · " }),
          el("span", { className: "draft-order-copy-code", textContent: shortCode }),
        )
      : el("span", { textContent: shortCode }),
  );
}

function syncWorksheetInputsVisibility() {
  const mode = state.rebalanceWorksheet.mode || "deploy_cash";
  document.querySelectorAll(".ws-mode-btn").forEach((b) => {
    b.setAttribute("aria-pressed", b.getAttribute("data-ws-mode") === mode ? "true" : "false");
  });
  const fNew = $("ws-field-new-cash");
  const fWdr = $("ws-field-withdraw");
  const fDaf = $("ws-field-daf");
  if (fNew) fNew.hidden = mode === "raise_cash";
  if (fWdr) fWdr.hidden = mode !== "raise_cash";
  if (fDaf) fDaf.hidden = mode === "raise_cash";
}

function renderWorksheetPresets(draft) {
  const wrap = $("ws-preset-chips");
  if (!wrap) return;
  wrap.replaceChildren();
  const ws = state.rebalanceWorksheet;
  const noSell = Number(draft?.zero_sell_cash_usd || 0);

  const presets =
    ws.mode === "raise_cash"
      ? [
          { label: "$5,000", val: 5000, inputId: "ws-withdraw", field: "withdrawUsd" },
          { label: "$10,000", val: 10000, inputId: "ws-withdraw", field: "withdrawUsd" },
          { label: "$25,000", val: 25000, inputId: "ws-withdraw", field: "withdrawUsd" },
        ]
      : [
          { label: "$2,500", val: 2500, inputId: "ws-new-cash", field: "newCashUsd" },
          { label: "$5,000", val: 5000, inputId: "ws-new-cash", field: "newCashUsd" },
          ...(noSell > 0
            ? [{ label: `${fmtUsd(noSell)} (Zero-Sell)`, val: noSell, inputId: "ws-new-cash", field: "newCashUsd" }]
            : [{ label: "$10,000", val: 10000, inputId: "ws-new-cash", field: "newCashUsd" }]),
        ];

  for (const p of presets) {
    const curVal = Number(ws[p.field] || 0);
    wrap.append(
      el(
        "button",
        {
          type: "button",
          className: "tb-chip num",
          "aria-pressed": Math.abs(curVal - p.val) < 1 ? "true" : "false",
          onClick: () => {
            ws[p.field] = p.val;
            const inp = $(p.inputId);
            if (inp) inp.value = String(p.val);
            void refreshRebalanceWorksheet();
          },
        },
        el("span", { textContent: p.label }),
      ),
    );
  }
}

export function renderRebalanceWorksheet() {
  const ws = state.rebalanceWorksheet;
  const draft = ws.draft;
  const ov = state.overview;
  syncWorksheetInputsVisibility();
  renderWorksheetPresets(draft);

  const driftPill = $("ws-drift-pill");
  const baseCaption = $("ws-base-caption");
  const callout = $("ws-callout");
  const driftWrap = $("ws-drift-wrap");
  const strip = $("ws-summary-strip");
  const ordersEl = $("ws-orders-container");
  const metaEl = $("ws-policy-meta");
  const stageBtn = $("ws-stage-btn");
  const critiqueBtn = $("ws-critique-btn");
  if (!driftWrap || !strip || !ordersEl) return;

  const pol = ov?.policy || {};
  if (metaEl) {
    metaEl.textContent = `Min trade ${fmtUsd(pol.min_trade_usd ?? 250)} · Proxy tickers from Targets · LTCG ${pol.default_ltcg_rate_pct ?? 15}% / STCG ${pol.default_stcg_rate_pct ?? 32}%`;
  }

  if (!ov || !(ov.accounts || []).length) {
    if (driftPill) {
      driftPill.className = "pill num";
      driftPill.textContent = "No holdings";
    }
    if (baseCaption) baseCaption.textContent = "";
    if (callout) callout.textContent = "Import or add brokerage accounts to run the deterministic 5/25 worksheet.";
    driftWrap.replaceChildren();
    strip.replaceChildren();
    ordersEl.replaceChildren();
    if (stageBtn) stageBtn.disabled = true;
    if (critiqueBtn) critiqueBtn.disabled = true;
    return;
  }

  if (ws.error) {
    if (callout) {
      callout.className = "worksheet-callout is-warm";
      callout.textContent = ws.error;
    }
  }

  if (!draft) {
    if (callout && !ws.error) {
      callout.className = "worksheet-callout";
      callout.textContent = ws.loading ? "Computing deterministic rebalance draft…" : "Adjust cash amounts to compute draft orders.";
    }
    if (stageBtn) stageBtn.disabled = true;
    return;
  }

  if (baseCaption) {
    baseCaption.textContent = `Core ${fmtUsd(draft.allocation_base_usd)} → Projected ${fmtUsd(draft.post_total_usd)}`;
  }
  if (driftPill) {
    driftPill.className = `pill num ${draft.after_breaches === 0 ? "pill-ok" : "pill-warm"}`;
    driftPill.textContent = `${draft.before_breaches} → ${draft.after_breaches} out of band`;
  }

  if (callout) {
    callout.replaceChildren();
    callout.className = `worksheet-callout${ws.mode === "full_tax_aware" ? " is-warm" : ""}`;
    if (ws.mode === "deploy_cash") {
      callout.append(
        el("strong", { textContent: "Buy-Only Hint: " }),
        draft.zero_sell_cash_usd > 0
          ? el("span", {
              textContent: `Adding ${fmtUsd(draft.zero_sell_cash_usd)} of fresh cash clears overweight drift with $0 taxable sales.`,
            })
          : el("span", { textContent: "Portfolio sleeves are already balanced; fresh cash allocates by target weights." }),
      );
    } else if (ws.mode === "raise_cash") {
      callout.append(
        el("strong", { textContent: "Withdrawal Order: " }),
        el("span", { textContent: "Draws idle cash above target first, then trims overweight sleeves prioritizing $0-tax loss lots." }),
      );
    } else {
      callout.append(
        el("strong", { textContent: "Tax-Aware Order: " }),
        el("span", { textContent: "Deploys new/excess cash and IRA/Roth exchanges before taxable trims, with wash-sale guards." }),
      );
    }
  }

  // Before -> After Drift Projection Table
  driftWrap.replaceChildren();
  const projs = draft.bucket_projections || [];
  if (projs.length) {
    const maxScale = Math.max(
      25,
      ...projs.map((b) => Math.max(Number(b.target_pct || 0), Number(b.current_pct || 0), Number(b.projected_pct || 0)) * 1.12),
    );
    const tbody = el("tbody");
    for (const b of projs) {
      const deltaUsd = Number(b.delta_usd || 0);
      const projDrift = Number(b.projected_drift_pct || 0);
      const deltaCls = b.projected_breached
        ? projDrift > 0
          ? "tb-delta-neg"
          : "tb-delta"
        : Math.abs(projDrift) < 0.05
          ? "tb-delta-flat"
          : "tb-delta-pos";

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
          el("td", { className: "num muted", "data-label": "Target", textContent: fmtPct(b.target_pct) }),
          el("td", { className: "num", "data-label": "Current", textContent: fmtPct(b.current_pct) }),
          el(
            "td",
            { className: "num strong", "data-label": "Projected" },
            el("span", { style: { marginRight: "0.45rem" }, textContent: fmtPct(b.projected_pct) }),
            el(
              "span",
              { className: "drift-mini", "aria-hidden": "true" },
              el("span", {
                className: "drift-mini-before",
                style: { width: `${Math.min(100, (Number(b.current_pct || 0) / maxScale) * 100).toFixed(1)}%`, background: b.color || "var(--accent)" },
              }),
              el("span", {
                className: "drift-mini-after",
                style: { width: `${Math.min(100, (Number(b.projected_pct || 0) / maxScale) * 100).toFixed(1)}%`, background: b.color || "var(--accent)" },
              }),
              el("span", {
                className: "drift-mini-target",
                style: { left: `${Math.min(100, (Number(b.target_pct || 0) / maxScale) * 100).toFixed(1)}%` },
              }),
            ),
          ),
          el(
            "td",
            { className: "num", "data-label": "Post Drift" },
            el("span", { className: `tb-delta ${deltaCls}`, textContent: fmtPct(projDrift, true) }),
          ),
          el("td", {
            className: `num ${deltaUsd > 0 ? "text-ok strong" : deltaUsd < 0 ? "text-warm strong" : "muted"}`,
            "data-label": "Planned Move",
            textContent: Math.abs(deltaUsd) >= 1 ? fmtUsd(deltaUsd, true) : "—",
          }),
        ),
      );
    }

    const mobileDriftList = el(
      "div",
      { className: "ws-drift-list", role: "region", "aria-label": "Projected sleeve drift summary" },
      projs.map((b) => {
        const deltaUsd = Number(b.delta_usd || 0);
        const projDrift = Number(b.projected_drift_pct || 0);
        const pillCls = b.projected_breached
          ? projDrift > 0
            ? "pill-warm"
            : "pill-info"
          : "pill-ok";
        const moveText =
          Math.abs(deltaUsd) >= 1
            ? `${fmtUsd(deltaUsd, true)} ${deltaUsd > 0 ? "buy" : "trim"}`
            : "Hold";
        return el(
          "div",
          { className: "ws-drift-item" },
          el(
            "div",
            { className: "ws-drift-item-top" },
            el(
              "span",
              { className: "ws-drift-item-name" },
              el("span", { className: "swatch", style: { background: b.color || "var(--accent)" } }),
              el("strong", { textContent: b.name }),
            ),
            el("span", {
              className: `num ws-drift-item-move ${deltaUsd > 0 ? "text-ok strong" : deltaUsd < 0 ? "text-warm strong" : "muted"}`,
              textContent: moveText,
            }),
          ),
          el(
            "div",
            { className: "ws-drift-item-bot" },
            el("span", { className: "muted num ws-drift-item-pcts", textContent: `${fmtPct(b.current_pct)} → ${fmtPct(b.projected_pct)}` }),
            el(
              "span",
              { className: "drift-mini ws-drift-item-bar", "aria-hidden": "true" },
              el("span", {
                className: "drift-mini-before",
                style: { width: `${Math.min(100, (Number(b.current_pct || 0) / maxScale) * 100).toFixed(1)}%`, background: b.color || "var(--accent)" },
              }),
              el("span", {
                className: "drift-mini-after",
                style: { width: `${Math.min(100, (Number(b.projected_pct || 0) / maxScale) * 100).toFixed(1)}%`, background: b.color || "var(--accent)" },
              }),
              el("span", {
                className: "drift-mini-target",
                style: { left: `${Math.min(100, (Number(b.target_pct || 0) / maxScale) * 100).toFixed(1)}%` },
              }),
            ),
            el("span", {
              className: `pill num ${pillCls}`,
              textContent: b.projected_breached ? fmtPct(projDrift, true) : "On band",
            }),
          ),
        );
      }),
    );

    driftWrap.append(
      el(
        "div",
        { className: "tb-table-wrapper stackable ws-drift-desktop", tabIndex: 0, role: "region", "aria-label": "Before to after projected allocation drift" },
        el(
          "table",
          {},
          el(
            "thead",
            {},
            el(
              "tr",
              {},
              el("th", { scope: "col", textContent: "Bucket" }),
              el("th", { scope: "col", className: "num", textContent: "Target" }),
              el("th", { scope: "col", className: "num", textContent: "Current" }),
              el("th", { scope: "col", className: "num", textContent: "Projected" }),
              el("th", { scope: "col", className: "num", textContent: "Post Drift" }),
              el("th", { scope: "col", className: "num", textContent: "Planned Move" }),
            ),
          ),
          tbody,
        ),
      ),
      mobileDriftList,
    );
  }

  // Summary Strip
  const sum = draft.summary || {};
  const totalBuys = Number(sum.total_buys_usd || 0);
  const totalSells = Number(sum.total_sells_usd || 0);
  const totalDaf = Number(sum.total_daf_usd || 0);
  const totalTax = Number(sum.total_est_tax_usd || 0);
  const washCount = Number(sum.wash_sale_count || 0);

  strip.replaceChildren(
    ...[
      { lbl: "Buys", val: fmtUsd(totalBuys), cls: "text-ok" },
      { lbl: "Sells / DAF", val: totalDaf > 0 ? `${fmtUsd(totalSells)} / ${fmtUsd(totalDaf)}` : fmtUsd(totalSells), cls: "" },
      { lbl: "Est. Tax Impact", val: fmtUsd(totalTax), cls: totalTax > 0 ? "text-warm" : "text-ok" },
      { lbl: "Wash-Sale Guards", val: washCount > 0 ? `${washCount} Flagged` : "Clear", cls: washCount > 0 ? "text-danger" : "text-ok" },
    ].map((c) =>
      el(
        "div",
        { className: "worksheet-summary-cell" },
        el("span", { className: "kpi-label", textContent: c.lbl }),
        el("span", { className: `worksheet-summary-val num ${c.cls}`, textContent: c.val }),
      ),
    ),
  );

  // Broker-grouped Draft Orders with CORE-4 .tb-copy-chip
  ordersEl.replaceChildren();
  const draftActions = draft.actions || [];
  if (!draftActions.length) {
    const emptyMsg =
      (sum.notes || [])[0] ||
      `Enter an amount above ${fmtUsd(draft.min_trade_usd ?? 250)} (or switch to Full Tax-Aware) to generate draft orders.`;
    ordersEl.append(el("div", { className: "card-well muted", style: { fontSize: "0.84rem" }, textContent: emptyMsg }));
  } else {
    const byAcct = new Map();
    for (const act of draftActions) {
      const key = `${act.institution || "Broker"} — ${act.account_name || "Account"}`;
      if (!byAcct.has(key)) byAcct.set(key, { key, tax_bucket: act.tax_bucket, items: [] });
      byAcct.get(key).items.push(act);
    }
    for (const grp of byAcct.values()) {
      const box = el(
        "div",
        { className: "checklist-group" },
        el(
          "div",
          { className: "checklist-group-header" },
          el("span", { textContent: grp.key }),
          el("span", { className: `pill ${taxBucketPillClass(grp.tax_bucket)}`, textContent: taxBucketLabel(grp.tax_bucket) }),
        ),
      );
      for (const act of grp.items) {
        const meta = actionPillMeta(act.action);
        box.append(
          el(
            "div",
            { className: "worksheet-order-row draft-order-row" },
            el(
              "div",
              { className: "draft-order-body" },
              el(
                "div",
                { className: "draft-order-head" },
                el(
                  "div",
                  { className: "row-inline draft-order-primary" },
                  el("span", { className: `pill ${meta.cls}`, textContent: meta.label }),
                  el("strong", { className: "num", textContent: `${act.ticker} — ${fmtUsd(act.amount_usd)}` }),
                  act.est_shares != null
                    ? el("span", { className: "muted num draft-order-shares", textContent: `(~${Number(act.est_shares).toFixed(2)} sh)` })
                    : null,
                  Number(act.est_tax_usd || 0) > 0
                    ? el("span", { className: "pill pill-warm num", textContent: `Est. Tax ${fmtUsd(act.est_tax_usd)}` })
                    : null,
                  act.wash_sale_warning ? el("span", { className: "pill pill-danger", textContent: "Wash-Sale Guard" }) : null,
                ),
                act.bucket_name
                  ? el("span", { className: "muted draft-order-sleeve", textContent: act.bucket_name })
                  : null,
              ),
              act.rationale ? el("div", { className: "draft-order-rationale", textContent: act.rationale }) : null,
              act.tax_note
                ? el("div", {
                    className: `draft-order-tax${act.wash_sale_warning ? " text-danger" : " muted"}`,
                    textContent: act.tax_note,
                  })
                : null,
            ),
            el(
              "div",
              {
                className: "tb-card-actions draft-order-actions",
                role: "group",
                "aria-label": `Order actions for ${meta.label} ${act.ticker}`,
              },
              makeOrderCopyChip(act, { detailed: true }),
            ),
          ),
        );
      }
      ordersEl.append(box);
    }
    if ((sum.notes || []).length) {
      ordersEl.append(
        el("p", {
          className: "muted",
          style: { fontSize: "0.78rem" },
          textContent: sum.notes.join(" "),
        }),
      );
    }
  }

  if (stageBtn) stageBtn.disabled = draftActions.length === 0;
  if (critiqueBtn) critiqueBtn.disabled = draftActions.length === 0;
}

export async function refreshRebalanceWorksheet() {
  const ov = state.overview;
  const ws = state.rebalanceWorksheet;
  if (!ov || !(ov.accounts || []).length) {
    _wsEpoch.abort();
    ws.draft = null;
    ws.loading = false;
    ws.error = "";
    renderRebalanceWorksheet();
    return;
  }
  const token = _wsEpoch.next();
  ws.loading = true;
  ws.error = "";
  try {
    const data = await api("/api/rebalance/preview", {
      method: "POST",
      signal: token.signal,
      body: {
        mode: ws.mode,
        new_cash_usd: ws.mode === "raise_cash" ? 0 : Math.max(0, Number(ws.newCashUsd) || 0),
        daf_gift_usd: ws.mode === "raise_cash" ? 0 : Math.max(0, Number(ws.dafGiftUsd) || 0),
        cash_withdraw_usd: ws.mode === "raise_cash" ? Math.max(0, Number(ws.withdrawUsd) || 0) : 0,
        pricing_mode: state.pricingMode,
      },
    });
    if (!token.isCurrent()) return;
    ws.draft = data.draft || null;
  } catch (err) {
    if (!token.isCurrent()) return;
    if (err?.name === "AbortError") return;
    ws.error = err.message || "Unable to compute rebalance draft.";
  } finally {
    if (token.isCurrent()) {
      ws.loading = false;
      renderRebalanceWorksheet();
    }
  }
}

function scheduleWorksheetRefresh() {
  window.clearTimeout(_wsDebounceTimer);
  _wsDebounceTimer = window.setTimeout(() => {
    void refreshRebalanceWorksheet();
  }, 180);
}

export function updateRebalanceTodoBadge() {
  const badge = $("badge-rebalance-todo");
  const tab = $("tab-rebalance");
  if (!badge) return;
  const openCount = (state.rebalancePlans || []).reduce(
    (sum, plan) => sum + (plan.actions || []).filter((a) => !a.is_completed).length,
    0,
  );
  if (openCount > 0) {
    const label = `${openCount} open ${openCount === 1 ? "trade" : "trades"} to execute`;
    setCountBadge(badge, openCount, ` open ${openCount === 1 ? "trade" : "trades"} to execute`);
    badge.title = label;
    if (tab) tab.title = label;
  } else {
    setCountBadge(badge, 0);
    badge.removeAttribute("title");
    if (tab) tab.removeAttribute("title");
  }
}

export function populateTradeAccountSelector() {
  const sel = $("trd-account");
  if (!sel) return;
  const prev = sel.value;
  sel.replaceChildren(el("option", { value: "", textContent: "(Select or general brokerage)" }));
  for (const acc of state.overview?.accounts || []) {
    sel.append(el("option", { value: acc.id, textContent: `${acc.name} (${taxBucketLabel(acc.tax_bucket)})` }));
  }
  if (prev && Array.from(sel.options).some((o) => o.value === prev)) {
    sel.value = prev;
  }
}

export function openTradeDialog(act) {
  populateTradeAccountSelector();
  $("trade-dialog-title").textContent = act ? `Edit Trade — ${act.ticker}` : "Add Trade to Checklist";
  $("trd-edit-id").value = act ? act.id : "";
  $("trd-account").value = act?.account_id || "";
  $("trd-action").value = act?.action || "buy";
  $("trd-ticker").value = act?.ticker || "";
  $("trd-amount").value = act?.amount_usd != null ? String(act.amount_usd) : "";
  $("trd-price").value = act?.est_price_usd ?? "";
  $("trd-bucket").value = act?.bucket_name || "";
  if ($("trd-est-tax")) {
    $("trd-est-tax").value = act?.est_tax_usd != null && Number(act.est_tax_usd) > 0 ? String(act.est_tax_usd) : "";
  }
  $("trd-rationale").value = act?.rationale || "";
  $("trd-tax-note").value = act?.tax_note || "";
  $("trd-notes").value = act?.notes || "";
  openDialog($("trade-dialog"), { initialFocus: $("trd-ticker") });
}

export function wireRebalanceControls() {
  // Delegated CORE-4 copy chips across worksheet draft & active execution checklist
  wireCopyButtons($("panel-rebalance"));

  // Deterministic Rebalance Worksheet (PORTFOLIO-1)
  document.querySelectorAll(".ws-mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const nextMode = btn.getAttribute("data-ws-mode") || "deploy_cash";
      if (state.rebalanceWorksheet.mode === nextMode) return;
      state.rebalanceWorksheet.mode = nextMode;
      syncWorksheetInputsVisibility();
      void refreshRebalanceWorksheet();
    });
  });

  $("ws-new-cash")?.addEventListener("input", () => {
    state.rebalanceWorksheet.newCashUsd = Math.max(0, parseFloat($("ws-new-cash").value) || 0);
    scheduleWorksheetRefresh();
  });
  $("ws-withdraw")?.addEventListener("input", () => {
    state.rebalanceWorksheet.withdrawUsd = Math.max(0, parseFloat($("ws-withdraw").value) || 0);
    scheduleWorksheetRefresh();
  });
  $("ws-daf")?.addEventListener("input", () => {
    state.rebalanceWorksheet.dafGiftUsd = Math.max(0, parseFloat($("ws-daf").value) || 0);
    scheduleWorksheetRefresh();
  });
  $("rebalance-worksheet-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    void refreshRebalanceWorksheet();
  });

  $("ws-stage-btn")?.addEventListener("click", async () => {
    const draft = state.rebalanceWorksheet.draft;
    if (!draft || !(draft.actions || []).length) return;
    const modeLabel =
      { deploy_cash: "Deploy Cash Draft", raise_cash: "Raise Cash Draft", full_tax_aware: "Tax-Aware Rebalance" }[
        draft.mode
      ] || "Rebalance Draft";
    const btn = $("ws-stage-btn");
    if (btn) btn.disabled = true;
    try {
      const res = await api("/api/rebalance/plans", {
        method: "POST",
        body: {
          title: `${new Date().toISOString().slice(0, 10)} — ${modeLabel}`,
          mode: draft.mode,
          new_cash_usd: draft.new_cash_usd || 0,
          daf_gift_usd: draft.daf_gift_usd || 0,
          cash_withdraw_usd: draft.cash_withdraw_usd || 0,
          min_trade_usd: draft.min_trade_usd ?? 250,
          pricing_mode: state.pricingMode,
          empty: false,
          summary: draft.summary || {},
          actions: draft.actions,
        },
      });
      state.selectedPlanId = res.plan.id;
      await refreshRebalancePlans();
      const totalTax = Number(draft.summary?.total_est_tax_usd || 0);
      showToast(
        `Staged ${draft.actions.length} trade(s) to checklist${totalTax > 0 ? ` · Est. Tax ${fmtUsd(totalTax)}` : ""}.`,
        { tone: "ok" },
      );
      scrollIntoViewSafe($("active-plan-checklist"), { block: "nearest" });
    } catch (err) {
      showToast(err.message, true);
    } finally {
      if (btn) btn.disabled = !(state.rebalanceWorksheet.draft?.actions || []).length;
    }
  });

  $("ws-critique-btn")?.addEventListener("click", () => {
    const draft = state.rebalanceWorksheet.draft;
    if (!draft || !(draft.actions || []).length) return;
    const lines = draft.actions
      .map(
        (a) =>
          `- ${String(a.action || "buy").toUpperCase()} ${a.ticker} ${fmtUsd(a.amount_usd)} in ${a.account_name} (${taxBucketLabel(a.tax_bucket)})${Number(a.est_tax_usd || 0) > 0 ? ` [est. tax ${fmtUsd(a.est_tax_usd)}]` : ""}${a.wash_sale_warning ? " [WASH-SALE RISK]" : ""}`,
      )
      .join("\n");
    actions.openAdvisorWithPrompt(
      `Critique this deterministic ${draft.mode} rebalance draft (est. tax ${fmtUsd(draft.summary?.total_est_tax_usd || 0)}, drift ${draft.before_breaches} -> ${draft.after_breaches} out of band):\n${lines}\n\nCheck tax-lot ordering, wash-sale risks, asset location, and whether any replacement ETF or bond rung would be cleaner.`,
    );
  });

  $("plan-with-ai-btn").addEventListener("click", () => {
    actions.setAdvisorOpen(true);
    $("advisor-input").value =
      "Review my current drift, unrealized gains/losses, and accounts (respecting my IPS, Legacy/DAF holdings, individual bonds, and auto-rebalancing accounts) and propose a practical set of trades to add to my Execution To-Do Checklist.";
    focusIfFinePointer($("advisor-input"));
  });

  $("new-empty-plan-btn").addEventListener("click", async () => {
    const label = await promptAction({
      title: "New Execution Checklist",
      label: "Optional checklist name",
      placeholder: "Leave blank for today's date",
      confirmLabel: "Create Checklist",
    });
    if (label === null) return;
    try {
      const data = await api("/api/rebalance/plans", {
        method: "POST",
        body: { title: label.trim(), empty: true, pricing_mode: state.pricingMode },
      });
      state.selectedPlanId = data.plan.id;
      await refreshRebalancePlans();
      showToast(`Created checklist: ${data.plan.title}`, { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("add-trade-btn")?.addEventListener("click", () => {
    if (!state.selectedPlanId) return;
    openTradeDialog(null);
  });

  $("trade-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("trd-edit-id").value;
    const accId = $("trd-account").value;
    const acc = (state.overview?.accounts || []).find((a) => a.id === accId);
    const amount = parseFloat($("trd-amount").value);
    const ticker = $("trd-ticker").value.trim().toUpperCase();
    if (!ticker || !Number.isFinite(amount) || amount <= 0) {
      showToast("Enter a valid ticker and positive dollar amount.", true);
      return;
    }
    const rawEstTax = $("trd-est-tax")?.value?.trim() ?? "";
    const parsedEstTax = rawEstTax === "" ? 0 : Math.max(0, parseFloat(rawEstTax) || 0);
    try {
      if (editId) {
        await api(`/api/rebalance/actions/${editId}`, {
          method: "PATCH",
          body: {
            account_id: acc ? acc.id : null,
            action: $("trd-action").value,
            est_price_usd: Number($("trd-price").value) || null,
            ticker,
            amount_usd: amount,
            est_tax_usd: parsedEstTax,
            bucket_name: $("trd-bucket").value.trim(),
            rationale: $("trd-rationale").value.trim(),
            tax_note: $("trd-tax-note").value.trim(),
            notes: $("trd-notes").value.trim(),
          },
        });
        showToast(`Updated ${ticker} trade.`, { tone: "ok" });
      } else {
        await api(`/api/rebalance/plans/${state.selectedPlanId}/actions`, {
          method: "POST",
          body: {
            account_id: acc ? acc.id : null,
            account_name: acc ? acc.name : "Brokerage Account",
            institution: acc ? acc.institution : "Brokerage",
            tax_bucket: acc ? acc.tax_bucket : "taxable",
            action: $("trd-action").value,
            est_price_usd: Number($("trd-price").value) || null,
            ticker,
            bucket_name: $("trd-bucket").value.trim(),
            amount_usd: amount,
            est_tax_usd: parsedEstTax,
            rationale: $("trd-rationale").value.trim(),
            tax_note: $("trd-tax-note").value.trim(),
            notes: $("trd-notes").value.trim(),
          },
        });
        showToast(`Added ${ticker} to checklist.`, { tone: "ok" });
      }
      closeDialog($("trade-dialog"), "");
      await refreshRebalancePlans();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("saved-plan-select").addEventListener("change", () => {
    state.selectedPlanId = $("saved-plan-select").value;
    renderActiveRebalancePlan();
  });

  $("apply-interim-btn").addEventListener("click", async () => {
    if (!state.selectedPlanId) return;
    const ok = await confirmAction({
      title: "Apply completed trades as interim snapshot?",
      body: "Creates interim snapshots dated today reflecting your checked-off trades. Your original broker statements remain untouched in snapshot history.",
      confirmLabel: "Apply Interim Snapshot",
    });
    if (!ok) return;
    try {
      const res = await api(`/api/rebalance/plans/${state.selectedPlanId}/apply-interim`, { method: "POST" });
      await Promise.all([actions.refreshOverview(), refreshRebalancePlans()]);
      showToast(`Applied completed trades to ${res.snapshots.length} interim account snapshot(s).`, { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("delete-plan-btn").addEventListener("click", async () => {
    if (!state.selectedPlanId) return;
    const ok = await confirmAction({
      title: "Delete this rebalance checklist?",
      body: "This removes the checklist and all its trade items permanently.",
      confirmLabel: "Delete Checklist",
      danger: true,
    });
    if (!ok) return;
    try {
      await api(`/api/rebalance/plans/${state.selectedPlanId}`, { method: "DELETE" });
      state.selectedPlanId = "";
      await refreshRebalancePlans();
      showToast("Deleted checklist.");
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

function actionPillMeta(action) {
  if (action === "buy") return { cls: "pill-ok", label: "Buy" };
  if (action === "donate_daf") return { cls: "pill-info", label: "Donate to DAF" };
  return { cls: "pill-warm", label: "Sell" };
}

export async function refreshRebalancePlans() {
  const data = await api("/api/rebalance/plans");
  state.rebalancePlans = data.plans || [];
  updateRebalanceTodoBadge();
  const sel = $("saved-plan-select");
  sel.replaceChildren();
  if (!state.rebalancePlans.length) {
    sel.append(el("option", { value: "", textContent: "No saved checklists yet" }));
    state.selectedPlanId = "";
  } else {
    for (const p of state.rebalancePlans) {
      const done = (p.actions || []).filter((a) => a.is_completed).length;
      sel.append(el("option", { value: p.id, textContent: `${p.title} (${done}/${p.actions.length})` }));
    }
    if (!state.selectedPlanId || !state.rebalancePlans.some((p) => p.id === state.selectedPlanId)) {
      state.selectedPlanId = state.rebalancePlans[0].id;
    }
    sel.value = state.selectedPlanId;
  }
  renderActiveRebalancePlan();
}

export function renderActiveRebalancePlan() {
  const container = $("active-plan-checklist");
  container.replaceChildren();
  const plan = state.rebalancePlans.find((p) => p.id === state.selectedPlanId);
  const hasPlan = Boolean(plan);
  if ($("saved-plan-toolbar")) $("saved-plan-toolbar").hidden = !hasPlan;
  if ($("saved-plan-select")) $("saved-plan-select").hidden = !hasPlan;
  if ($("print-rebalance-btn")) $("print-rebalance-btn").hidden = !hasPlan;
  if ($("add-trade-btn")) $("add-trade-btn").hidden = !hasPlan;
  if ($("apply-interim-btn")) $("apply-interim-btn").hidden = !hasPlan;
  if ($("delete-plan-btn")) $("delete-plan-btn").hidden = !hasPlan;

  if (!plan) {
    container.append(
      el("p", {
        className: "muted checklists-empty-hint",
        textContent: "No checklists yet. Stage a draft above or start a new checklist.",
      }),
    );
    return;
  }

  const planActions = plan.actions || [];
  const doneCount = planActions.filter((a) => a.is_completed).length;
  $("apply-interim-btn").disabled = !planActions.some(
    (act) => act.is_completed && act.account_id && !act.interim_snapshot_id,
  );

  const totalBuys = planActions.filter((a) => a.action === "buy").reduce((s, a) => s + Number(a.amount_usd || 0), 0);
  const totalSells = planActions.filter((a) => a.action === "sell").reduce((s, a) => s + Number(a.amount_usd || 0), 0);
  const totalDaf = planActions.filter((a) => a.action === "donate_daf").reduce((s, a) => s + Number(a.amount_usd || 0), 0);
  const totalEstTax = planActions.reduce((s, a) => s + Math.max(0, Number(a.est_tax_usd || 0)), 0);
  const summaryParts = [];
  if (totalBuys > 0) summaryParts.push(`Buys ${fmtUsd(totalBuys)}`);
  if (totalSells > 0) summaryParts.push(`Sells ${fmtUsd(totalSells)}`);
  if (totalDaf > 0) summaryParts.push(`DAF ${fmtUsd(totalDaf)}`);

  container.append(
    el(
      "div",
      { className: "row-between", style: { marginBottom: "0.75rem" } },
      el(
        "div",
        { className: "row-inline" },
        el("strong", { textContent: `${doneCount} of ${planActions.length} trades completed` }),
        plan.interim_applied_at
          ? el("span", { className: "pill pill-ok", textContent: `Interim Snapshot Applied ${plan.interim_applied_at.slice(0, 10)}` })
          : null,
      ),
      el(
        "div",
        { className: "row-inline" },
        el("span", { className: "muted num", textContent: summaryParts.join(" · ") || "Empty checklist" }),
        planActions.length > 0
          ? el("span", {
              className: `pill num ${totalEstTax > 0 ? "pill-warm" : "pill-ok"}`,
              textContent: `Est. Tax ${fmtUsd(totalEstTax)}`,
            })
          : null,
      ),
    ),
  );

  // Group actions by Institution + Account Name so user opens each broker once!
  const groups = new Map();
  for (const act of planActions) {
    const key = `${act.institution || "Broker"} — ${act.account_name || "Account"}`;
    if (!groups.has(key)) groups.set(key, { key, tax_bucket: act.tax_bucket, items: [] });
    groups.get(key).items.push(act);
  }

  const stack = el("div", { style: { display: "flex", flexDirection: "column", gap: "0.85rem" } });
  for (const group of groups.values()) {
    const grpEl = el(
      "div",
      { className: "checklist-group" },
      el(
        "div",
        { className: "checklist-group-header" },
        el("span", { textContent: group.key }),
        el("span", { className: `pill ${taxBucketPillClass(group.tax_bucket)}`, textContent: taxBucketLabel(group.tax_bucket) }),
      ),
    );

    for (const act of group.items) {
      const applied = Boolean(act.interim_snapshot_id);
      const chk = el("input", { type: "checkbox", checked: Boolean(act.is_completed), disabled: applied });
      chk.addEventListener("change", async () => {
        try {
          await api(`/api/rebalance/actions/${act.id}`, {
            method: "PATCH",
            body: { is_completed: chk.checked },
          });
          await refreshRebalancePlans();
        } catch (err) {
          chk.checked = !chk.checked;
          showToast(err.message, true);
        }
      });

      const execIn = el("input", {
        type: "number",
        step: "0.01",
        className: "checklist-inline-input checklist-exec-input",
        placeholder: `Executed (${fmtUsd(act.amount_usd)})`,
        value: act.executed_amount_usd ?? "",
        disabled: applied,
      });
      execIn.addEventListener("change", async () => {
        await api(`/api/rebalance/actions/${act.id}`, {
          method: "PATCH",
          body: { executed_amount_usd: execIn.value === "" ? null : parseFloat(execIn.value) },
        });
        showToast("Saved executed amount.");
      });

      const noteIn = el("input", {
        type: "text",
        className: "checklist-inline-input checklist-note-input",
        placeholder: "Order #, settled date…",
        value: act.notes || "",
      });
      noteIn.addEventListener("change", async () => {
        await api(`/api/rebalance/actions/${act.id}`, {
          method: "PATCH",
          body: { notes: noteIn.value },
        });
      });

      const actLabel = actionPillMeta(act.action).label;
      const chkLabel = el(
        "label",
        { className: "checklist-check-wrap" },
        chk,
        el("span", { className: "visually-hidden", textContent: `Mark ${actLabel} ${act.ticker} completed` }),
      );

      /** @type {import("toolbox-ui").CardPrimaryAction[]} */
      const checklistPrimary = [
        {
          label: "Ask",
          icon: "robot",
          variant: "ai",
          className: "ask-advisor-link",
          title: `Ask AI Advisor about this ${act.ticker} trade`,
          ariaLabel: `Ask AI Advisor about ${actLabel} ${act.ticker}`,
          onClick: () => {
            actions.openAdvisorWithPrompt(
              `Review this planned rebalance trade: ${actLabel} ${act.ticker} (${fmtUsd(act.amount_usd)}) in ${act.account_name || "Brokerage Account"} (${taxBucketLabel(act.tax_bucket)})${act.bucket_name ? ` for ${act.bucket_name}` : ""}. Check tax impact, wash-sale risks, and whether a better lot or account exists.`,
            );
          },
        },
      ];
      /** @type {import("toolbox-ui").ActionMenuItem[]} */
      const checklistOverflow = [
        {
          label: applied ? "Edit Trade (Applied)" : "Edit Trade",
          icon: "edit",
          disabled: applied,
          onSelect: () => openTradeDialog(act),
        },
        { divider: true },
        {
          label: "Remove",
          icon: "trash",
          tone: "danger",
          onSelect: async () => {
            const backup = {
              account_id: act.account_id || null,
              account_name: act.account_name || "",
              institution: act.institution || "",
              tax_bucket: act.tax_bucket || "taxable",
              action: act.action || "buy",
              ticker: act.ticker,
              target_ticker: act.target_ticker || "",
              bucket_id: act.bucket_id || "",
              bucket_name: act.bucket_name || "",
              amount_usd: Number(act.amount_usd || 0),
              est_shares: act.est_shares,
              est_price_usd: act.est_price_usd,
              rationale: act.rationale || "",
              tax_note: act.tax_note || "",
              est_tax_usd: Number(act.est_tax_usd || 0),
              notes: act.notes || "",
            };
            try {
              await api(`/api/rebalance/actions/${act.id}`, { method: "DELETE" });
              await refreshRebalancePlans();
              showToast(`Removed ${act.ticker} from checklist`, {
                tone: "warm",
                durationMs: 5000,
                onUndo: async () => {
                  await api(`/api/rebalance/plans/${plan.id}/actions`, { method: "POST", body: backup });
                  await refreshRebalancePlans();
                  showToast(`Restored ${act.ticker} trade.`, { tone: "ok" });
                },
              });
            } catch (err) {
              showToast(err.message, true);
            }
          },
        },
      ];

      grpEl.append(
        el(
          "div",
          { className: `checklist-item${act.is_completed ? " completed" : ""}` },
          el(
            "div",
            { className: "checklist-item-body" },
            chkLabel,
            el(
              "div",
              { className: "checklist-meta" },
              el(
                "div",
                { className: "row-between" },
                el(
                  "div",
                  { className: "row-inline" },
                  el("span", { className: `pill ${actionPillMeta(act.action).cls}`, textContent: actLabel }),
                  el("strong", { textContent: `${act.ticker} — ${fmtUsd(act.amount_usd)}` }),
                  act.est_shares != null ? el("span", { className: "muted num", textContent: `(~${Number(act.est_shares).toFixed(2)} shares)` }) : null,
                  applied ? el("span", { className: "pill pill-ok", textContent: "Applied" }) : null,
                  Number(act.est_tax_usd || 0) > 0
                    ? el("span", { className: "pill pill-warm num", textContent: `Est. Tax ${fmtUsd(act.est_tax_usd)}` })
                    : null,
                  act.wash_sale_warning ? el("span", { className: "pill pill-danger", textContent: "Wash-Sale Risk" }) : null,
                ),
                act.bucket_name
                  ? el("span", { className: "muted", style: { fontSize: "0.8rem" }, textContent: act.bucket_name })
                  : null,
              ),
              el("div", { style: { fontSize: "0.86rem" }, textContent: act.rationale }),
              el("div", { className: act.wash_sale_warning ? "text-danger" : "muted", style: { fontSize: "0.82rem" }, textContent: act.tax_note }),
              el("div", { className: "row-inline", style: { marginTop: "0.25rem" } }, execIn, noteIn),
            ),
          ),
          createCardActions({
            primary: checklistPrimary,
            overflow: checklistOverflow,
            meta: makeOrderCopyChip(act),
            ariaLabel: `Actions for ${actLabel} ${act.ticker}`,
            moreLabel: `More actions for ${act.ticker}`,
            className: "checklist-card-actions",
          }),
        ),
      );
    }
    stack.append(grpEl);
  }
  container.append(stack);
}
