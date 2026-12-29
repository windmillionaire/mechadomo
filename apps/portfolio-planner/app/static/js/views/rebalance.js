/* Persistent Rebalance Execution To-Do Checklists and trade modal. */

import { closeDialog, focusIfFinePointer, openDialog } from "toolbox-ui";
import { fmtUsd } from "../../charts.js";
import { api } from "../api.js";
import {
  $,
  confirmAction,
  el,
  makeRobotIcon,
  makeUiIcon,
  promptAction,
  setCountBadge,
  showToast,
  taxBucketLabel,
  taxBucketPillClass,
} from "../dom.js";
import { actions, state } from "../state.js";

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
  $("trd-rationale").value = act?.rationale || "";
  $("trd-tax-note").value = act?.tax_note || "";
  $("trd-notes").value = act?.notes || "";
  openDialog($("trade-dialog"), { initialFocus: $("trd-ticker") });
}

export function wireRebalanceControls() {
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
  if ($("add-trade-btn")) $("add-trade-btn").hidden = !plan;
  $("apply-interim-btn").hidden = !plan;
  $("delete-plan-btn").hidden = !plan;

  if (!plan) {
    container.append(
      el("p", {
        className: "muted",
        textContent:
          "No checklists yet. Click 'Plan Trades' above to collaborate on a tax-aware trade list, or promote an idea from What-If Lab.",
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
      el("span", { className: "muted num", textContent: summaryParts.join(" · ") || "Empty checklist" }),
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
        placeholder: "Execution notes (order #, settled date...)",
        value: act.notes || "",
      });
      noteIn.addEventListener("change", async () => {
        await api(`/api/rebalance/actions/${act.id}`, {
          method: "PATCH",
          body: { notes: noteIn.value },
        });
      });

      grpEl.append(
        el(
          "div",
          { className: `checklist-item${act.is_completed ? " completed" : ""}` },
          chk,
          el(
            "div",
            { className: "checklist-meta" },
            el(
              "div",
              { className: "row-between" },
              el(
                "div",
                { className: "row-inline" },
                el("span", { className: `pill ${actionPillMeta(act.action).cls}`, textContent: actionPillMeta(act.action).label }),
                el("strong", { textContent: `${act.ticker} — ${fmtUsd(act.amount_usd)}` }),
                act.est_shares != null ? el("span", { className: "muted num", textContent: `(~${Number(act.est_shares).toFixed(2)} shares)` }) : null,
                act.wash_sale_warning ? el("span", { className: "pill pill-danger", textContent: "Wash-Sale Risk" }) : null,
              ),
              el(
                "div",
                { className: "row-inline", style: { flexWrap: "nowrap" } },
                act.bucket_name ? el("span", { className: "muted", style: { fontSize: "0.8rem" }, textContent: act.bucket_name }) : null,
                el(
                  "button",
                  {
                    type: "button",
                    className: "btn btn-ai btn-sm ask-advisor-link",
                    title: `Ask AI Advisor about this ${act.ticker} trade`,
                    "aria-label": `Ask AI Advisor about ${actionPillMeta(act.action).label} ${act.ticker}`,
                    onClick: () => {
                      actions.openAdvisorWithPrompt(
                        `Review this planned rebalance trade: ${actionPillMeta(act.action).label} ${act.ticker} (${fmtUsd(act.amount_usd)}) in ${act.account_name || "Brokerage Account"} (${taxBucketLabel(act.tax_bucket)})${act.bucket_name ? ` for ${act.bucket_name}` : ""}. Check tax impact, wash-sale risks, and whether a better lot or account exists.`,
                      );
                    },
                  },
                  makeRobotIcon(14),
                  el("span", { textContent: "Ask" }),
                ),
                el("button", {
                  type: "button",
                  className: "btn btn-ghost btn-sm",
                  textContent: applied ? "Applied" : "Edit",
                  disabled: applied,
                  onClick: () => openTradeDialog(act),
                }),
                el(
                  "button",
                  {
                    type: "button",
                    className: "btn-icon btn-icon-danger",
                    title: "Remove this item from the checklist",
                    "aria-label": `Remove ${act.action} ${act.ticker}`,
                    onClick: async () => {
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
                  makeUiIcon("close"),
                ),
              ),
            ),
            el("div", { style: { fontSize: "0.86rem" }, textContent: act.rationale }),
            el("div", { className: act.wash_sale_warning ? "text-danger" : "muted", style: { fontSize: "0.82rem" }, textContent: act.tax_note }),
            el("div", { className: "row-inline", style: { marginTop: "0.25rem" } }, execIn, noteIn),
          ),
        ),
      );
    }
    stack.append(grpEl);
  }
  container.append(stack);
}
