import { closeDialog, disableAutofill, openDialog } from "toolbox-ui";
import { fmtExactUsd, fmtUsd } from "../../charts.js";
import { api } from "../api.js";
import { $, localIsoDate, scopeLabel, showToast } from "../dom.js";
import { buildCategoryPickerOptions, closeActivePicker, createCategoryPicker } from "../picker.js";
import { actions, state } from "../state.js";

// ── Modal: Inspect Exact Matching Rows & Merchant Drill-Down (S1) ─────────────

let inspectDirty = false;
let inspectRuleSampleTx = null;

function renderInspectDialogRows(rows, tbody, statusEl, emptyText) {
  tbody.replaceChildren();
  if (!rows.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 5;
    td.className = "muted";
    td.textContent = emptyText;
    tr.append(td);
    tbody.append(tr);
    return;
  }

  for (const tx of rows) {
    const tr = document.createElement("tr");

    const tdDate = document.createElement("td");
    tdDate.dataset.label = "Date";
    tdDate.className = "num tx-date-td";
    const dateVal = document.createElement("div");
    dateVal.textContent = tx.tx_date;
    tdDate.append(dateVal);
    const postedDate = String(tx.posted_date || "").trim();
    if (postedDate && postedDate !== tx.tx_date) {
      const postedEl = document.createElement("div");
      postedEl.className = "inspect-posted-date muted num";
      postedEl.dataset.meta = "posted-date";
      postedEl.textContent = `Posted ${postedDate}`;
      tdDate.append(postedEl);
    }

    const tdDesc = document.createElement("td");
    tdDesc.dataset.label = "Description";
    tdDesc.className = "inspect-desc-td";
    const dBox = document.createElement("div");
    dBox.className = "tx-merchant-cell";
    const rawSpan = document.createElement("span");
    rawSpan.className = "tx-raw";
    rawSpan.textContent = tx.raw_description;
    dBox.append(rawSpan);

    if (tx.account_name) {
      const acctSub = document.createElement("div");
      acctSub.className = "inspect-acct-sub muted";
      acctSub.textContent = tx.account_name;
      dBox.append(acctSub);
    }

    const checkNo = String(tx.check_number || "").trim();
    const srcCat = String(tx.source_category || "").trim();
    if (checkNo || srcCat) {
      const metaRow = document.createElement("div");
      metaRow.className = "inspect-meta-row";
      if (checkNo) {
        const chkPill = document.createElement("span");
        chkPill.className = "pill inspect-meta-pill num";
        chkPill.dataset.meta = "check-number";
        chkPill.textContent = `Check #${checkNo}`;
        metaRow.append(chkPill);
      }
      if (srcCat) {
        const srcPill = document.createElement("span");
        srcPill.className = "pill inspect-meta-pill";
        srcPill.dataset.meta = "source-category";
        srcPill.title = "Bank CSV source category";
        srcPill.textContent = `Bank: ${srcCat}`;
        metaRow.append(srcPill);
      }
      dBox.append(metaRow);
    }

    const memoIn = disableAutofill(document.createElement("input"));
    memoIn.className = "tx-memo-input";
    memoIn.value = tx.memo || "";
    memoIn.placeholder = "Add note...";
    memoIn.setAttribute("aria-label", `Memo for ${tx.raw_description}`);
    memoIn.addEventListener("change", async () => {
      try {
        await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { memo: memoIn.value } });
        inspectDirty = true;
        statusEl.textContent = "Saved note.";
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });
    dBox.append(memoIn);

    const isSplit = Boolean(tx.is_split && Array.isArray(tx.splits) && tx.splits.length >= 2);
    if (isSplit || tx.manual_lock) {
      const provRow = document.createElement("div");
      provRow.className = "inspect-prov-row";
      if (isSplit) {
        const spPill = document.createElement("span");
        spPill.className = "pill pill-accent";
        spPill.textContent = `Split · ${tx.splits.length}`;
        provRow.append(spPill);
      } else if (tx.manual_lock) {
        const lockPill = document.createElement("span");
        lockPill.className = "pill pill-warm";
        lockPill.textContent = "Manual Lock";
        const unlockBtn = document.createElement("button");
        unlockBtn.type = "button";
        unlockBtn.className = "btn btn-sm inspect-release-btn";
        unlockBtn.textContent = "Release Lock";
        unlockBtn.title = "Allow merchant rules to update this transaction";
        unlockBtn.addEventListener("click", async () => {
          unlockBtn.disabled = true;
          try {
            await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { manual_lock: false } });
            tx.manual_lock = false;
            inspectDirty = true;
            provRow.remove();
            statusEl.textContent = "Released manual lock.";
          } catch (err) {
            unlockBtn.disabled = false;
            showToast(err.message, { tone: "danger" });
          }
        });
        provRow.append(lockPill, unlockBtn);
      }
      dBox.append(provRow);
    }
    tdDesc.append(dBox);

    const tdCat = document.createElement("td");
    tdCat.dataset.label = "Category";
    tdCat.className = "inspect-cat-td";
    if (isSplit) {
      const editSplitBtn = document.createElement("button");
      editSplitBtn.type = "button";
      editSplitBtn.className = "btn btn-sm";
      editSplitBtn.textContent = `Edit ${tx.splits.length}-way Split`;
      editSplitBtn.addEventListener("click", () => {
        closeDialog($("inspect-rows-dialog"));
        actions.openSplitDialog(tx);
      });
      tdCat.append(editSplitBtn);
    } else {
      const picker = createCategoryPicker({
        options: buildCategoryPickerOptions(tx.entity_scope, { valueKey: "id", includeBlank: true }),
        value: tx.category_id || "",
        ariaLabel: `Category for ${tx.raw_description}`,
        onChange: async (newVal, _opt, changed) => {
          if (!changed) return;
          try {
            await api(`/api/transactions/${tx.id}`, {
              method: "PATCH",
              body: { category_id: newVal || null },
            });
            inspectDirty = true;
            statusEl.textContent = "Saved category.";
          } catch (err) {
            showToast(err.message, { tone: "danger" });
          }
        },
      });
      tdCat.append(picker);
    }

    const tdFlow = document.createElement("td");
    tdFlow.dataset.label = "Flow";
    tdFlow.className = "inspect-flow-td";
    const fWrap = document.createElement("div");
    fWrap.className = "tx-flow-row";
    if (!isSplit) {
      const flowSel = document.createElement("select");
      flowSel.className = "inline-select";
      flowSel.setAttribute("aria-label", `Flow for ${tx.raw_description}`);
      for (const [val, lbl] of [
        ["expense", "Expense"],
        ["tax", "Tax"],
        ["transfer", "Transfer"],
        ["income", "Income"],
        ["refund", "Refund"],
      ]) {
        const opt = new Option(lbl, val);
        if (tx.flow_kind === val) opt.selected = true;
        flowSel.append(opt);
      }
      flowSel.addEventListener("change", async () => {
        try {
          await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { flow_kind: flowSel.value } });
          inspectDirty = true;
          statusEl.textContent = `Updated flow to ${flowSel.value}.`;
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });

      const oneOffBtn = document.createElement("button");
      oneOffBtn.type = "button";
      oneOffBtn.className = `pill ${tx.is_one_off ? "pill-warm" : "pill-toggle"}`;
      oneOffBtn.setAttribute("aria-pressed", String(Boolean(tx.is_one_off)));
      oneOffBtn.style.cursor = "pointer";
      oneOffBtn.textContent = tx.is_one_off ? "One-off ✓" : "One-off";
      oneOffBtn.addEventListener("click", async () => {
        const nextVal = !tx.is_one_off;
        try {
          await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { is_one_off: nextVal } });
          tx.is_one_off = nextVal;
          oneOffBtn.className = `pill ${tx.is_one_off ? "pill-warm" : "pill-toggle"}`;
          oneOffBtn.setAttribute("aria-pressed", String(Boolean(tx.is_one_off)));
          oneOffBtn.textContent = tx.is_one_off ? "One-off ✓" : "One-off";
          inspectDirty = true;
          statusEl.textContent = tx.is_one_off ? "Flagged as one-off." : "Cleared one-off flag.";
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });

      fWrap.append(flowSel, oneOffBtn);

      if (Math.abs(Number(tx.amount_usd || 0)) >= 0.01) {
        const spBtn = document.createElement("button");
        spBtn.type = "button";
        spBtn.className = "btn btn-sm";
        spBtn.textContent = "Split";
        spBtn.addEventListener("click", () => {
          closeDialog($("inspect-rows-dialog"));
          actions.openSplitDialog(tx);
        });
        fWrap.append(spBtn);
      }
    } else {
      const note = document.createElement("span");
      note.className = "muted";
      note.textContent = "Allocated by split lines";
      fWrap.append(note);
    }
    tdFlow.append(fWrap);

    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Amount";
    tdAmt.className = `num strong inspect-amt-td ${tx.amount_usd > 0 ? "text-ok" : ""}`;
    tdAmt.textContent = fmtExactUsd(tx.amount_usd, tx.amount_usd > 0);

    tr.append(tdDate, tdDesc, tdCat, tdFlow, tdAmt);
    tbody.append(tr);
  }
}

export async function openMerchantDrilldown(merchantRef) {
  const dialog = $("inspect-rows-dialog");
  const tbody = $("inspect-rows-tbody");
  const statusEl = $("inspect-rows-status");
  const statsEl = $("inspect-merchant-stats");
  const ruleBtn = $("inspect-rows-rule-btn");
  inspectDirty = false;
  inspectRuleSampleTx = null;

  const mkey = merchantRef.merchant_key || merchantRef.merchant_name || "";
  const displayName = merchantRef.merchant_name || mkey || "Merchant";

  $("inspect-rows-title").textContent = displayName;
  $("inspect-rows-pill").textContent = "Loading…";
  $("inspect-rows-sub").textContent = `All-time charge history for "${mkey}" — edits save immediately.`;
  if (statsEl) {
    statsEl.hidden = true;
    statsEl.replaceChildren();
  }
  if (ruleBtn) ruleBtn.hidden = true;
  statusEl.textContent = "Loading full merchant history...";
  tbody.replaceChildren();
  openDialog(dialog);

  try {
    const params = new URLSearchParams({
      scope: "combined",
      merchant_key: mkey,
      limit: "500",
    });
    const res = await api(`/api/transactions?${params.toString()}`);
    const rows = res.transactions || [];
    const totalCount = Number(res.total_count ?? rows.length);
    const summary = res.summary || null;

    const ov = state.overview || {};
    const winFrom = ov.date_from || "";
    const winTo = ov.date_to || "";
    const anchorYear = (winTo || rows[0]?.tx_date || localIsoDate(0)).slice(0, 4);

    const hasExpenseRows = summary
      ? (summary.expense_count > 0 || rows.some((r) => r.flow_kind === "refund"))
      : rows.some((r) => r.flow_kind === "expense" || r.flow_kind === "refund");

    const spendVal = (r) => {
      const fk = r.flow_kind || "expense";
      const amt = Number(r.amount_usd || 0);
      if (hasExpenseRows) {
        return (fk === "expense" || fk === "refund") ? -amt : 0;
      }
      return Math.abs(amt);
    };

    const ytdTotal = rows
      .filter((r) => String(r.tx_date || "").startsWith(anchorYear))
      .reduce((acc, r) => acc + spendVal(r), 0);
    const windowTotal = rows
      .filter((r) => (!winFrom || r.tx_date >= winFrom) && (!winTo || r.tx_date <= winTo))
      .reduce((acc, r) => acc + spendVal(r), 0);
    const allTimeTotal = summary && hasExpenseRows
      ? Number(summary.net_spend_usd || 0)
      : rows.reduce((acc, r) => acc + spendVal(r), 0);
    const avgTicket = summary && summary.expense_count > 0
      ? Number(summary.avg_expense_usd || 0)
      : (rows.length ? rows.reduce((acc, r) => acc + Math.abs(Number(r.amount_usd || 0)), 0) / rows.length : 0);

    $("inspect-rows-pill").textContent = `${totalCount} Tx · ${fmtUsd(allTimeTotal)} All-Time`;

    if (statsEl && rows.length) {
      statsEl.hidden = false;
      statsEl.replaceChildren();
      const boxes = [
        { label: `Active Window (${ov.timeframe_label || "Window"})`, value: fmtExactUsd(windowTotal) },
        { label: `YTD ${anchorYear}`, value: fmtExactUsd(ytdTotal) },
        { label: "All-Time Total", value: fmtExactUsd(allTimeTotal) },
        { label: "Avg Ticket", value: fmtExactUsd(avgTicket) },
      ];
      for (const b of boxes) {
        const div = document.createElement("div");
        div.className = "inspect-stat-box";
        const lab = document.createElement("div");
        lab.className = "inspect-stat-label";
        lab.textContent = b.label;
        const val = document.createElement("div");
        val.className = "inspect-stat-val num";
        val.textContent = b.value;
        div.append(lab, val);
        statsEl.append(div);
      }
    }

    inspectRuleSampleTx = rows[0] || {
      merchant_key: mkey,
      merchant_name: displayName,
      entity_scope: merchantRef.entity_scope || "personal",
      category_id: merchantRef.category_id || "",
      flow_kind: merchantRef.flow_kind || "expense",
    };
    if (ruleBtn) ruleBtn.hidden = !mkey;

    statusEl.textContent = rows.length
      ? `Showing ${rows.length}${totalCount > rows.length ? ` of ${totalCount}` : ""} charges — edit any row inline or create a rule.`
      : "No transactions found for this merchant.";
    renderInspectDialogRows(rows, tbody, statusEl, "No transactions found for this merchant.");
  } catch (err) {
    statusEl.textContent = `Failed to load merchant history: ${err.message}`;
  }
}

export async function openInspectRowsDialog(suggestion) {
  const dialog = $("inspect-rows-dialog");
  const tbody = $("inspect-rows-tbody");
  const statusEl = $("inspect-rows-status");
  const statsEl = $("inspect-merchant-stats");
  const ruleBtn = $("inspect-rows-rule-btn");
  inspectDirty = false;
  inspectRuleSampleTx = null;

  $("inspect-rows-title").textContent = suggestion.clean_name || suggestion.merchant_key;
  $("inspect-rows-pill").textContent = `${suggestion.tx_count} Tx · ${fmtUsd(suggestion.total_usd)}`;
  $("inspect-rows-sub").textContent = `Exact uncategorized rows matching "${suggestion.merchant_key}" (${scopeLabel(suggestion.entity_scope)}) — changes save immediately.`;
  if (statsEl) {
    statsEl.hidden = true;
    statsEl.replaceChildren();
  }
  if (ruleBtn) ruleBtn.hidden = true;
  statusEl.textContent = "Loading exact rows...";
  tbody.replaceChildren();
  openDialog(dialog);

  try {
    const params = new URLSearchParams({
      scope: suggestion.entity_scope || "combined",
      merchant_key: suggestion.merchant_key,
      only_uncategorized: "true",
      limit: "200",
    });
    const res = await api(`/api/transactions?${params.toString()}`);
    const rows = res.transactions || [];
    const totalExact = rows.reduce((acc, r) => acc + Math.abs(Number(r.amount_usd || 0)), 0);
    $("inspect-rows-pill").textContent = `${rows.length} Tx · ${fmtUsd(totalExact)}`;
    statusEl.textContent = rows.length ? "Edit any row individually below, or click Done to return." : "All rows in this group are categorized.";
    renderInspectDialogRows(rows, tbody, statusEl, "No remaining uncategorized rows in this group.");
  } catch (err) {
    statusEl.textContent = `Failed to load rows: ${err.message}`;
  }
}

export function wireInspectEvents() {
  $("inspect-rows-rule-btn")?.addEventListener("click", () => {
    const sample = inspectRuleSampleTx;
    closeDialog($("inspect-rows-dialog"));
    if (sample) actions.openRuleDialogFromTx(sample);
  });
  $("inspect-rows-dialog").addEventListener("close", async () => {
    closeActivePicker({ restoreLabel: true });
    if (inspectDirty) {
      inspectDirty = false;
      await actions.refreshAll();
    }
  });
}
