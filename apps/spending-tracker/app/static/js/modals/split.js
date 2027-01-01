import { closeDialog, disableAutofill, openDialog, tbIcon } from "toolbox-ui";
import { fmtExactUsd } from "../../charts.js";
import { api } from "../api.js";
import { $, llcLabel, showToast } from "../dom.js";
import { buildCategoryPickerOptions, closeActivePicker, createCategoryPicker } from "../picker.js";
import { actions, state } from "../state.js";

// ── SPENDING-2: Zero-Sum Split Transaction Workbench ──────────────────────────

let activeTx = null;
/** @type {Array<{ pickerValue: string, entity_scope: string, is_one_off: boolean, amountStr: string, memo: string }>} */
let draftLegs = [];
let activeOnSaved = null;

function toCents(val) {
  const num = Number(val);
  if (!Number.isFinite(num)) return 0;
  return Math.round(num * 100);
}

function centsToInput(cents) {
  if (!Number.isFinite(cents) || cents <= 0) return "";
  return (cents / 100).toFixed(2);
}

function parentTotalCents() {
  return Math.abs(toCents(activeTx?.amount_usd || 0));
}

function parentSign() {
  return Number(activeTx?.amount_usd || 0) >= 0 ? 1 : -1;
}

function defaultFlowForParent() {
  const raw = activeTx?.flow_kind || "expense";
  if (raw === "refund" && parentSign() > 0) return "refund";
  if (raw === "income" && parentSign() > 0) return "income";
  return parentSign() > 0 ? "refund" : "expense";
}

function legPickerValueFromRow(row) {
  const fk = row?.flow_kind || "";
  if (fk === "tax" || fk === "transfer" || fk === "income") {
    return `__flow:${fk}`;
  }
  return row?.category_id || "";
}

function parsePickerValue(pickerValue) {
  if (typeof pickerValue === "string" && pickerValue.startsWith("__flow:")) {
    return {
      category_id: null,
      flow_kind: pickerValue.slice("__flow:".length),
    };
  }
  return {
    category_id: pickerValue || null,
    flow_kind: defaultFlowForParent(),
  };
}

function createEmptyLeg(scope = "personal") {
  return {
    pickerValue: "",
    entity_scope: scope === "llc" ? "llc" : "personal",
    is_one_off: false,
    amountStr: "",
    memo: "",
  };
}

function updateBalanceFooter() {
  const targetCents = parentTotalCents();
  const allocatedCents = draftLegs.reduce((acc, leg) => {
    const c = toCents(leg.amountStr);
    return acc + (c > 0 ? c : 0);
  }, 0);
  const diffCents = targetCents - allocatedCents;
  const allPositive = draftLegs.length >= 2 && draftLegs.every((leg) => toCents(leg.amountStr) > 0);
  const isBalanced = diffCents === 0 && allPositive && targetCents > 0;

  const progress = $("split-progress");
  const fill = $("split-progress-fill");
  const ratio = targetCents > 0 ? Math.max(0, Math.min(1, allocatedCents / targetCents)) : 0;
  if (progress) {
    progress.setAttribute("aria-valuenow", String(Math.round(ratio * 100)));
    progress.classList.toggle("is-balanced", isBalanced);
    progress.classList.toggle("is-over", diffCents < 0);
  }
  if (fill) {
    fill.style.transform = `scaleX(${ratio})`;
  }

  const allocEl = $("split-allocated-text");
  if (allocEl) {
    allocEl.textContent = `${fmtExactUsd(allocatedCents / 100)} / ${fmtExactUsd(targetCents / 100)}`;
  }

  const badge = $("split-balance-badge");
  if (badge) {
    if (isBalanced) {
      badge.className = "pill pill-ok num";
      badge.textContent = "Balanced · $0.00 remaining";
    } else if (diffCents > 0) {
      badge.className = "pill pill-warm num";
      badge.textContent = `${fmtExactUsd(diffCents / 100)} unallocated`;
    } else if (diffCents < 0) {
      badge.className = "pill pill-danger num";
      badge.textContent = `Over by ${fmtExactUsd(Math.abs(diffCents) / 100)}`;
    } else {
      badge.className = "pill pill-warm num";
      badge.textContent = "Enter a positive amount on every line";
    }
  }

  const fillBtn = $("split-fill-remaining-btn");
  if (fillBtn) {
    fillBtn.hidden = diffCents <= 0;
    if (diffCents > 0) {
      const lbl = fillBtn.querySelector("span") || fillBtn;
      lbl.textContent = `Fill Rest`;
      fillBtn.title = `Fill remaining ${fmtExactUsd(diffCents / 100)}`;
      fillBtn.setAttribute("aria-label", `Fill remaining ${fmtExactUsd(diffCents / 100)}`);
    }
  }

  const prorateBtn = $("split-prorate-tax-btn");
  if (prorateBtn) {
    const filledCount = draftLegs.filter((l) => toCents(l.amountStr) > 0).length;
    prorateBtn.disabled = !(diffCents > 0 && filledCount >= 2);
  }

  const saveBtn = $("split-save-btn");
  if (saveBtn) {
    saveBtn.disabled = !isBalanced;
  }
}

function renderSplitLegs() {
  const list = $("split-legs-list");
  if (!list) return;
  closeActivePicker({ restoreLabel: true });
  list.replaceChildren();

  const lbl = llcLabel();

  draftLegs.forEach((leg, idx) => {
    const row = document.createElement("div");
    row.className = "split-leg-row";

    const indexEl = document.createElement("span");
    indexEl.className = "split-leg-idx num muted";
    const idxPrefix = document.createElement("span");
    idxPrefix.className = "split-leg-idx-prefix";
    idxPrefix.textContent = "Line ";
    const idxNum = document.createElement("span");
    idxNum.textContent = String(idx + 1);
    indexEl.append(idxPrefix, idxNum);

    const catWrap = document.createElement("div");
    catWrap.className = "split-leg-cat";
    const picker = createCategoryPicker({
      options: buildCategoryPickerOptions(leg.entity_scope, {
        valueKey: "id",
        includeBlank: true,
        includeFlows: true,
      }),
      value: leg.pickerValue,
      ariaLabel: `Split line ${idx + 1} category or flow`,
      onChange: (newVal) => {
        leg.pickerValue = newVal;
        if (newVal && !newVal.startsWith("__flow:")) {
          const cat = state.categories.find((c) => c.id === newVal);
          if (cat && (cat.entity_scope === "personal" || cat.entity_scope === "llc")) {
            leg.entity_scope = cat.entity_scope;
            scopeSel.value = cat.entity_scope;
          }
        }
      },
    });
    catWrap.append(picker);

    const scopeSel = document.createElement("select");
    scopeSel.className = "split-leg-scope";
    scopeSel.setAttribute("aria-label", `Split line ${idx + 1} scope`);
    scopeSel.append(new Option("Personal", "personal"), new Option(lbl, "llc"));
    scopeSel.value = leg.entity_scope;
    scopeSel.addEventListener("change", () => {
      leg.entity_scope = scopeSel.value === "llc" ? "llc" : "personal";
      renderSplitLegs();
    });

    const oneOffBtn = document.createElement("button");
    oneOffBtn.type = "button";
    const syncOneOffBtn = () => {
      oneOffBtn.className = `pill split-leg-oneoff ${leg.is_one_off ? "pill-warm" : "pill-toggle"}`;
      oneOffBtn.setAttribute("aria-pressed", String(Boolean(leg.is_one_off)));
      oneOffBtn.replaceChildren();
      if (leg.is_one_off) oneOffBtn.append(tbIcon("check", "sm"));
      const txt = document.createElement("span");
      txt.textContent = "One-off";
      oneOffBtn.append(txt);
    };
    syncOneOffBtn();
    oneOffBtn.addEventListener("click", () => {
      leg.is_one_off = !leg.is_one_off;
      syncOneOffBtn();
    });

    const amtIn = disableAutofill(document.createElement("input"));
    amtIn.type = "number";
    amtIn.step = "0.01";
    amtIn.min = "0.01";
    amtIn.inputMode = "decimal";
    amtIn.className = "split-leg-amt num";
    amtIn.placeholder = "0.00";
    amtIn.value = leg.amountStr;
    amtIn.setAttribute("aria-label", `Split line ${idx + 1} amount USD`);
    amtIn.addEventListener("input", () => {
      leg.amountStr = amtIn.value;
      updateBalanceFooter();
    });

    const memoIn = disableAutofill(document.createElement("input"));
    memoIn.type = "text";
    memoIn.className = "split-leg-memo";
    memoIn.placeholder = "Optional note";
    memoIn.value = leg.memo;
    memoIn.setAttribute("aria-label", `Split line ${idx + 1} memo`);
    memoIn.addEventListener("input", () => {
      leg.memo = memoIn.value;
    });

    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn-icon btn-icon-ghost btn-icon-danger split-leg-remove";
    rmBtn.setAttribute("aria-label", `Remove split line ${idx + 1}`);
    rmBtn.disabled = draftLegs.length <= 2;
    rmBtn.append(tbIcon("trash", "sm"));
    rmBtn.addEventListener("click", () => {
      if (draftLegs.length <= 2) return;
      draftLegs.splice(idx, 1);
      renderSplitLegs();
    });

    row.append(indexEl, catWrap, scopeSel, oneOffBtn, amtIn, memoIn, rmBtn);
    list.append(row);
  });

  updateBalanceFooter();
}

export function openSplitDialog(tx, { onSaved = null } = {}) {
  if (!tx) return;
  const totalCents = Math.abs(toCents(tx.amount_usd || 0));
  if (totalCents <= 0) {
    showToast("Zero-dollar transactions cannot be split.", { tone: "warm" });
    return;
  }

  activeTx = tx;
  activeOnSaved = typeof onSaved === "function" ? onSaved : null;

  $("split-dialog-title").textContent = tx.is_split ? "Edit Split Transaction" : "Split Transaction";
  $("split-anchor-merchant").textContent = tx.merchant_name || tx.raw_description || "Transaction";
  $("split-anchor-meta").textContent = [tx.tx_date, tx.account_name].filter(Boolean).join(" · ");
  $("split-anchor-amount").textContent = fmtExactUsd(tx.amount_usd, Number(tx.amount_usd || 0) > 0);

  const existingSplits = Array.isArray(tx.splits) ? tx.splits : [];
  if (existingSplits.length >= 2) {
    draftLegs = existingSplits.map((sp) => ({
      pickerValue: legPickerValueFromRow(sp),
      entity_scope: sp.entity_scope === "llc" ? "llc" : "personal",
      is_one_off: Boolean(sp.is_one_off),
      amountStr: centsToInput(Math.abs(toCents(sp.amount_usd))),
      memo: sp.memo || "",
    }));
  } else {
    const baseScope = tx.entity_scope === "llc" ? "llc" : "personal";
    draftLegs = [
      {
        pickerValue: legPickerValueFromRow(tx),
        entity_scope: baseScope,
        is_one_off: Boolean(tx.is_one_off),
        amountStr: "",
        memo: tx.memo || "",
      },
      createEmptyLeg(baseScope),
    ];
  }

  const removeBtn = $("split-remove-btn");
  if (removeBtn) removeBtn.hidden = existingSplits.length < 2;

  renderSplitLegs();
  openDialog($("split-dialog"));
}

export function wireSplitDialogEvents() {
  const dlg = $("split-dialog");
  if (!dlg) return;

  dlg.addEventListener("close", () => {
    closeActivePicker({ restoreLabel: true });
    activeTx = null;
    activeOnSaved = null;
    draftLegs = [];
  });

  $("split-add-line-btn")?.addEventListener("click", () => {
    if (draftLegs.length >= 25) {
      showToast("Maximum of 25 split lines per transaction.", { tone: "warm" });
      return;
    }
    const lastScope = draftLegs[draftLegs.length - 1]?.entity_scope || activeTx?.entity_scope || "personal";
    draftLegs.push(createEmptyLeg(lastScope));
    renderSplitLegs();
  });

  $("split-even-btn")?.addEventListener("click", () => {
    if (!draftLegs.length) return;
    const total = parentTotalCents();
    const n = draftLegs.length;
    const base = Math.floor(total / n);
    let rem = total - base * n;
    draftLegs.forEach((leg) => {
      const share = base + (rem > 0 ? 1 : 0);
      if (rem > 0) rem -= 1;
      leg.amountStr = centsToInput(share);
    });
    renderSplitLegs();
  });

  $("split-prorate-tax-btn")?.addEventListener("click", () => {
    const total = parentTotalCents();
    const legCents = draftLegs.map((l) => Math.max(0, toCents(l.amountStr)));
    const sumFilled = legCents.reduce((a, b) => a + b, 0);
    const remaining = total - sumFilled;
    const filledIndices = legCents.map((c, i) => (c > 0 ? i : -1)).filter((i) => i >= 0);
    if (remaining <= 0 || filledIndices.length < 2) return;

    // Largest-remainder proportional allocation so cents sum exactly to parent total
    const rawAdditions = filledIndices.map((idx) => {
      const exact = (remaining * legCents[idx]) / sumFilled;
      const whole = Math.floor(exact);
      return { idx, whole, frac: exact - whole };
    });
    let left = remaining - rawAdditions.reduce((a, item) => a + item.whole, 0);
    rawAdditions.sort((a, b) => b.frac - a.frac);
    for (let i = 0; i < rawAdditions.length && left > 0; i += 1) {
      rawAdditions[i].whole += 1;
      left -= 1;
    }
    for (const item of rawAdditions) {
      draftLegs[item.idx].amountStr = centsToInput(legCents[item.idx] + item.whole);
    }
    renderSplitLegs();
  });

  $("split-fill-remaining-btn")?.addEventListener("click", () => {
    const total = parentTotalCents();
    const allocated = draftLegs.reduce((acc, l) => acc + Math.max(0, toCents(l.amountStr)), 0);
    const remaining = total - allocated;
    if (remaining <= 0 || !draftLegs.length) return;
    const targetLeg = draftLegs.find((l) => toCents(l.amountStr) <= 0) || draftLegs[draftLegs.length - 1];
    const nextCents = Math.max(0, toCents(targetLeg.amountStr)) + remaining;
    targetLeg.amountStr = centsToInput(nextCents);
    renderSplitLegs();
  });

  $("split-remove-btn")?.addEventListener("click", async () => {
    if (!activeTx) return;
    const txId = activeTx.id;
    const prevSplits = (activeTx.splits || []).map((sp) => ({
      category_id: sp.category_id || null,
      entity_scope: sp.entity_scope || "personal",
      flow_kind: sp.flow_kind || "expense",
      is_one_off: Boolean(sp.is_one_off),
      amount_usd: Number(sp.amount_usd),
      memo: sp.memo || "",
    }));
    const savedCb = activeOnSaved;
    try {
      await api(`/api/transactions/${encodeURIComponent(txId)}/splits`, { method: "DELETE" });
      state.expandedSplitTxIds.delete(txId);
      closeDialog(dlg);
      await actions.refreshAll({ preserveTxScroll: true });
      if (savedCb) await savedCb();
      showToast("Split removed — restored parent transaction.", {
        tone: "warm",
        onUndo: prevSplits.length >= 2
          ? async () => {
            await api(`/api/transactions/${encodeURIComponent(txId)}/splits`, {
              method: "PUT",
              body: { splits: prevSplits },
            });
            state.expandedSplitTxIds.add(txId);
            await actions.refreshAll({ preserveTxScroll: true });
            showToast("Restored transaction split.", { tone: "ok" });
          }
          : null,
      });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("split-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!activeTx) return;
    const sign = parentSign();
    const txId = activeTx.id;
    const savedCb = activeOnSaved;
    const payload = {
      splits: draftLegs.map((leg) => {
        const parsed = parsePickerValue(leg.pickerValue);
        return {
          category_id: parsed.category_id,
          flow_kind: parsed.flow_kind,
          entity_scope: leg.entity_scope,
          is_one_off: Boolean(leg.is_one_off),
          amount_usd: Number(((sign * toCents(leg.amountStr)) / 100).toFixed(2)),
          memo: (leg.memo || "").trim(),
        };
      }),
    };
    try {
      await api(`/api/transactions/${encodeURIComponent(txId)}/splits`, {
        method: "PUT",
        body: payload,
      });
      state.expandedSplitTxIds.add(txId);
      closeDialog(dlg);
      await actions.refreshAll({ preserveTxScroll: true });
      if (savedCb) await savedCb();
      showToast(`Saved ${payload.splits.length}-way split.`, { tone: "ok" });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });
}
