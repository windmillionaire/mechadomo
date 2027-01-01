import { closeDialog, disableAutofill, openDialog, rafThrottle, tbIcon } from "toolbox-ui";
import { fmtExactUsd, fmtUsd } from "../../charts.js";
import { api, downloadExport } from "../api.js";
import { $, confirmAction, formatBadgeLabel, formatMonthLabel, llcLabel, scopeLabel, showToast } from "../dom.js";
import { parseSmartTxSearch } from "../nl_parser.js";
import { refreshPendingOfflineActions, removeOfflineActions } from "../offline.js";
import { buildCategoryPickerOptions, closeActivePicker, createCategoryPicker } from "../picker.js";
import { actions, controllers, state } from "../state.js";

const SUPPORTS_POPOVER =
  typeof HTMLElement !== "undefined" && Object.hasOwn(HTMLElement.prototype, "popover");

const SHORT_MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

let activeEditTx = null;
let editTxCategoryPicker = null;
let editTxScope = "personal";

function formatShortTxDate(iso) {
  if (!iso || iso.length < 10) return iso || "";
  const m = Number(iso.slice(5, 7));
  const d = Number(iso.slice(8, 10));
  const mon = SHORT_MONTH_NAMES[m - 1] || iso.slice(5, 7);
  return `${mon} ${d}`;
}

function fmtCompactStripUsd(value, signed = false) {
  const num = Number(value || 0);
  const abs = Math.abs(num);
  if (abs >= 100000) {
    const k = (abs / 1000).toFixed(1).replace(/\.0$/, "");
    const prefix = num < 0 ? "-" : (signed && num > 0 ? "+" : "");
    return `${prefix}$${k}k`;
  }
  return fmtUsd(num, signed);
}

function hideActionPopover(pop) {
  if (!pop) return;
  if (SUPPORTS_POPOVER) {
    try {
      if (pop.matches(":popover-open")) pop.hidePopover();
    } catch {
      // ignore if disconnected
    }
  }
  pop.classList.remove(":popover-open");
}

function showActionPopover(pop, anchorEl) {
  if (!pop || !anchorEl) return;
  if (SUPPORTS_POPOVER) {
    try {
      if (!pop.matches(":popover-open")) pop.showPopover();
    } catch {
      pop.classList.add(":popover-open");
    }
  } else {
    pop.classList.add(":popover-open");
  }
  const pad = 8;
  const vv = window.visualViewport;
  const vvLeft = vv ? vv.offsetLeft : 0;
  const vvTop = vv ? vv.offsetTop : 0;
  const vvW = vv ? vv.width : window.innerWidth;
  const vvH = vv ? vv.height : window.innerHeight;
  const aRect = anchorEl.getBoundingClientRect();
  const pRect = pop.getBoundingClientRect();
  const pW = pRect.width || 200;
  const pH = pRect.height || 180;
  let x = aRect.right - pW;
  let y = aRect.bottom + 6;
  if (y + pH > vvTop + vvH - pad) {
    y = aRect.top - pH - 6;
  }
  x = Math.max(vvLeft + pad, Math.min(x, vvLeft + vvW - pW - pad));
  y = Math.max(vvTop + pad, Math.min(y, vvTop + vvH - pH - pad));
  pop.style.left = `${Math.round(x)}px`;
  pop.style.top = `${Math.round(y)}px`;
}

function countActiveTxFilters() {
  const f = state.txFilters;
  let n = 0;
  if (f.account_id) n += 1;
  if (f.category_id) n += 1;
  if (f.flow_kind) n += 1;
  if (f.min_amount || f.max_amount) n += 1;
  if (f.only_one_off) n += 1;
  if (f.month) n += 1;
  return n;
}

function syncMobileFilterBadge() {
  const btn = $("tx-open-filters-btn");
  const badge = $("tx-filter-count");
  const count = countActiveTxFilters();
  if (btn) btn.classList.toggle("has-active", count > 0);
  if (badge) {
    const sp = badge.querySelector("span") || badge;
    sp.textContent = String(count);
    badge.hidden = count === 0;
  }
}

async function deleteTransactionWithConfirm(tx) {
  if (!tx) return;
  const txSplits = Array.isArray(tx.splits) ? tx.splits : [];
  const isSplit = Boolean(tx.is_split && txSplits.length >= 2);
  const ok = await confirmAction({
    title: "Delete transaction?",
    body: `Delete "${tx.merchant_name || tx.raw_description}" (${fmtExactUsd(tx.amount_usd)}) on ${tx.tx_date}?`,
    confirmLabel: "Delete",
    danger: true,
  });
  if (!ok) return;
  const snapshot = {
    account_id: tx.account_id,
    tx_date: tx.tx_date,
    merchant_name: tx.merchant_name || tx.raw_description,
    raw_description: tx.raw_description || tx.merchant_name,
    amount_usd: Number(tx.amount_usd),
    flow_kind: tx.flow_kind,
    entity_scope: tx.entity_scope,
    category_id: tx.category_id || null,
    is_one_off: Boolean(tx.is_one_off),
    memo: tx.memo || "",
  };
  const prevSplits = isSplit
    ? txSplits.map((sp) => ({
        category_id: sp.category_id || null,
        entity_scope: sp.entity_scope || "personal",
        flow_kind: sp.flow_kind || "expense",
        is_one_off: Boolean(sp.is_one_off),
        amount_usd: Number(sp.amount_usd),
        memo: sp.memo || "",
      }))
    : [];
  try {
    await api(`/api/transactions/${tx.id}`, { method: "DELETE" });
    state.selectedTxIds.delete(tx.id);
    state.expandedSplitTxIds.delete(tx.id);
    await actions.refreshAll({ preserveTxScroll: true });
    showToast(`Deleted "${snapshot.merchant_name}".`, {
      tone: "warm",
      onUndo: async () => {
        const restored = await api("/api/transactions", { method: "POST", body: snapshot });
        if (prevSplits.length >= 2 && restored?.transaction?.id) {
          await api(`/api/transactions/${restored.transaction.id}/splits`, {
            method: "PUT",
            body: { splits: prevSplits },
          });
        }
        await actions.refreshAll({ preserveTxScroll: true });
        showToast(`Restored "${snapshot.merchant_name}".`, { tone: "ok" });
      },
    });
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

function syncEditScopeButtons(scope) {
  editTxScope = scope === "llc" ? "llc" : "personal";
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-tx-edit-scope]")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.txEditScope === editTxScope));
  });
}

function mountEditCategoryPicker(scope, value) {
  const slot = $("tx-edit-cat-slot");
  if (!slot) return;
  editTxCategoryPicker = createCategoryPicker({
    options: buildCategoryPickerOptions(scope, { valueKey: "id", includeBlank: true }),
    value: value || "",
    ariaLabel: "Transaction category",
    onChange: (newVal) => {
      if (newVal) {
        const cat = state.categories.find((c) => c.id === newVal);
        if (cat && (cat.entity_scope === "personal" || cat.entity_scope === "llc")) {
          syncEditScopeButtons(cat.entity_scope);
        }
      }
    },
  });
  slot.replaceChildren(editTxCategoryPicker);
}

export function openTxEditDialog(tx) {
  if (!tx) return;
  const dlg = $("tx-edit-dialog");
  if (!dlg) return;
  activeEditTx = tx;
  const txSplits = Array.isArray(tx.splits) ? tx.splits : [];
  const isSplit = Boolean(tx.is_split && txSplits.length >= 2);

  $("tx-edit-merchant").textContent = tx.merchant_name || tx.raw_description || "Transaction";
  $("tx-edit-meta").textContent = [tx.tx_date, tx.account_name].filter(Boolean).join(" · ");
  const rawEl = $("tx-edit-raw");
  if (rawEl) {
    const showRaw = tx.raw_description && tx.raw_description !== tx.merchant_name;
    rawEl.hidden = !showRaw;
    rawEl.textContent = showRaw ? tx.raw_description : "";
  }
  const amtEl = $("tx-edit-amount");
  if (amtEl) {
    amtEl.textContent = fmtExactUsd(tx.amount_usd, Number(tx.amount_usd || 0) > 0);
    amtEl.className = `tx-edit-amount num ${Number(tx.amount_usd || 0) > 0 ? "text-ok" : ""}`;
  }

  const splitBanner = $("tx-edit-split-banner");
  const fieldsBox = $("tx-edit-fields");
  if (splitBanner) {
    splitBanner.hidden = !isSplit;
    if (isSplit) {
      $("tx-edit-split-info").textContent = `Split into ${txSplits.length} allocation lines`;
    }
  }
  if (fieldsBox) fieldsBox.hidden = isSplit;

  if (!isSplit) {
    const flowSel = $("tx-edit-flow");
    if (flowSel) flowSel.value = tx.flow_kind || "expense";
    syncEditScopeButtons(tx.entity_scope || "personal");
    const catField = $("tx-edit-cat-field");
    const showCat = tx.flow_kind === "expense" || tx.flow_kind === "refund";
    if (catField) catField.hidden = !showCat;
    mountEditCategoryPicker(editTxScope, tx.category_id || "");
    const oneOffIn = $("tx-edit-oneoff");
    if (oneOffIn) oneOffIn.checked = Boolean(tx.is_one_off);
  }

  const memoIn = $("tx-edit-memo");
  if (memoIn) memoIn.value = tx.memo || "";

  const splitBtn = $("tx-edit-split-btn");
  if (splitBtn) {
    splitBtn.hidden = Math.abs(Number(tx.amount_usd || 0)) < 0.01;
    (splitBtn.querySelector("span") || splitBtn).textContent = isSplit ? "Edit Split" : "Split";
  }

  openDialog(dlg);
}

function openRowActionsPopover(tx, anchorEl) {
  const pop = $("tx-row-actions-popover");
  if (!pop || !tx) return;
  const txSplits = Array.isArray(tx.splits) ? tx.splits : [];
  const isSplit = Boolean(tx.is_split && txSplits.length >= 2);
  pop.replaceChildren();

  const addItem = (label, iconName, onClick, { danger = false } = {}) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `tx-action-pop-item${danger ? " is-danger" : ""}`;
    if (iconName) btn.append(tbIcon(iconName, "sm"));
    const sp = document.createElement("span");
    sp.textContent = label;
    btn.append(sp);
    btn.addEventListener("click", () => {
      hideActionPopover(pop);
      onClick();
    });
    pop.append(btn);
  };

  addItem("Edit Details", "edit", () => openTxEditDialog(tx));
  if (Math.abs(Number(tx.amount_usd || 0)) >= 0.01) {
    addItem(isSplit ? "Edit Split" : "Split Transaction", "plus", () => actions.openSplitDialog(tx));
  }
  addItem("Create Rule", "filter", () => actions.openRuleDialogFromTx(tx));
  addItem("Merchant History", "search", () => actions.openMerchantDrilldown(tx));
  if (!isSplit) {
    addItem(tx.is_one_off ? "Clear One-off Flag" : "Flag as One-off", "bookmark", async () => {
      const prevOneOff = Boolean(tx.is_one_off);
      try {
        await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { is_one_off: !prevOneOff } });
        await actions.refreshAll({ preserveTxScroll: true });
        showToast(!prevOneOff ? "Flagged as one-off." : "Cleared one-off flag.", {
          onUndo: async () => {
            await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { is_one_off: prevOneOff } });
            await actions.refreshAll({ preserveTxScroll: true });
          },
        });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });
  }
  const sep = document.createElement("div");
  sep.className = "tx-action-pop-sep";
  pop.append(sep);
  addItem("Delete", "trash", () => deleteTransactionWithConfirm(tx), { danger: true });

  showActionPopover(pop, anchorEl);
}

function openMobileActionsPopover(anchorEl) {
  const pop = $("tx-mobile-actions-popover");
  if (!pop) return;
  pop.replaceChildren();

  const addItem = (label, iconName, onClick, { accent = false } = {}) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `tx-action-pop-item${accent ? " is-accent" : ""}`;
    if (iconName) btn.append(tbIcon(iconName, "sm"));
    const sp = document.createElement("span");
    sp.textContent = label;
    btn.append(sp);
    btn.addEventListener("click", () => {
      hideActionPopover(pop);
      onClick();
    });
    pop.append(btn);
  };

  addItem(
    state.txMobileSelectMode ? "Done Selecting" : "Select Multiple",
    "check",
    () => {
      state.txMobileSelectMode = !state.txMobileSelectMode;
      if (!state.txMobileSelectMode) state.selectedTxIds.clear();
      renderTransactionsTable();
    },
  );
  const aiBtn = $("tx-ai-categorize-btn");
  if (aiBtn && !aiBtn.hidden) {
    addItem("Categorize Unknowns", "robot", () => actions.launchInlineCategorizer({ autoStart: false }), { accent: true });
  }
  addItem("Export CSV", "download", () => downloadExport("csv"));
  if (countActiveTxFilters() > 0 || state.txFilters.search) {
    const sep = document.createElement("div");
    sep.className = "tx-action-pop-sep";
    pop.append(sep);
    addItem("Reset Filters", "close", () => $("tx-reset-filters-btn")?.click());
  }

  showActionPopover(pop, anchorEl);
}

function renderMobileTransactionsList(rows, queuedTxs) {
  const list = $("tx-mobile-list");
  const mobStrip = $("tx-mobile-totals-strip");
  if (mobStrip) {
    mobStrip.replaceChildren();
    const s = state.txSummary;
    if (s && s.total_count > 0) {
      mobStrip.hidden = false;
      const addKpi = (label, value, extraClass = "") => {
        const box = document.createElement("div");
        box.className = "tx-mob-kpi";
        const k = document.createElement("span");
        k.className = "tx-mob-kpi-k";
        k.textContent = label;
        const v = document.createElement("span");
        v.className = `tx-mob-kpi-v${extraClass ? ` ${extraClass}` : ""}`;
        v.textContent = value;
        box.append(k, v);
        mobStrip.append(box);
      };
      const fk = state.txFilters.flow_kind;
      if (fk === "tax" || fk === "transfer" || fk === "income") {
        addKpi("Outflows", fmtCompactStripUsd(s.outflows_usd || 0));
        addKpi("Inflows", fmtCompactStripUsd(s.inflows_usd || 0, true), s.inflows_usd > 0 ? "text-ok" : "");
        addKpi("Net", fmtCompactStripUsd(s.net_cashflow_usd || 0, true));
      } else {
        addKpi("Net Spend", fmtCompactStripUsd(s.net_spend_usd || 0));
        addKpi("Avg Row", s.expense_count > 0 ? fmtCompactStripUsd(s.avg_expense_usd || 0) : "—");
        addKpi("Inflows", s.inflows_usd > 0 ? fmtCompactStripUsd(s.inflows_usd, true) : "$0", s.inflows_usd > 0 ? "text-ok" : "");
      }
    } else {
      mobStrip.hidden = true;
    }
  }

  if (!list) return;
  list.replaceChildren();

  for (const qItem of queuedTxs) {
    const p = qItem.payload || {};
    const card = document.createElement("div");
    card.className = "tx-mob-card tx-mob-card-queued";

    const top = document.createElement("div");
    top.className = "tx-mob-top";
    const merch = document.createElement("span");
    merch.className = "tx-mob-merch";
    merch.textContent = p.merchant_name || "Queued transaction";
    const amt = document.createElement("span");
    amt.className = `tx-mob-amt num ${Number(p.amount_usd || 0) >= 0 ? "text-ok" : ""}`;
    amt.textContent = fmtExactUsd(p.amount_usd || 0, Number(p.amount_usd || 0) > 0);
    top.append(merch, amt);

    const bot = document.createElement("div");
    bot.className = "tx-mob-bot";
    const meta = document.createElement("span");
    meta.className = "num";
    meta.textContent = `${formatShortTxDate(p.tx_date)} · ${p._account_name || "Account"}`;
    const badges = document.createElement("span");
    badges.className = "tx-mob-badges";
    const qPill = document.createElement("span");
    qPill.className = "pill pill-queued";
    qPill.textContent = "Queued Offline";
    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn btn-ghost btn-sm text-danger";
    rmBtn.textContent = "Remove";
    rmBtn.addEventListener("click", async () => {
      await removeOfflineActions([qItem.client_id]);
      await refreshPendingOfflineActions();
      renderTransactionsTable();
      showToast("Removed queued transaction.");
    });
    badges.append(qPill, rmBtn);
    bot.append(meta, badges);
    card.append(top, bot);
    list.append(card);
  }

  if (!rows.length && !queuedTxs.length) {
    const empty = document.createElement("p");
    empty.className = "muted tx-mob-empty";
    empty.textContent = "No transactions match the current filters.";
    list.append(empty);
    return;
  }

  const lbl = llcLabel();
  for (const tx of rows) {
    const txSplits = Array.isArray(tx.splits) ? tx.splits : [];
    const isSplit = Boolean(tx.is_split && txSplits.length >= 2);
    const isSelected = state.selectedTxIds.has(tx.id);

    const card = document.createElement("button");
    card.type = "button";
    card.className = `tx-mob-card${isSelected ? " is-selected" : ""}`;
    if (state.txMobileSelectMode) {
      card.setAttribute("aria-pressed", String(isSelected));
    }
    card.addEventListener("click", () => {
      if (state.txMobileSelectMode) {
        if (state.selectedTxIds.has(tx.id)) state.selectedTxIds.delete(tx.id);
        else state.selectedTxIds.add(tx.id);
        card.classList.toggle("is-selected", state.selectedTxIds.has(tx.id));
        card.setAttribute("aria-pressed", String(state.selectedTxIds.has(tx.id)));
        syncTxBulkBar();
        return;
      }
      openTxEditDialog(tx);
    });

    const top = document.createElement("span");
    top.className = "tx-mob-top";

    const merchWrap = document.createElement("span");
    merchWrap.className = "tx-mob-merch-wrap";
    if (state.txMobileSelectMode) {
      const checkMark = document.createElement("span");
      checkMark.className = `tx-mob-select-box${isSelected ? " is-checked" : ""}`;
      checkMark.setAttribute("aria-hidden", "true");
      if (isSelected) checkMark.append(tbIcon("check", "sm"));
      merchWrap.append(checkMark);
    }
    const merch = document.createElement("span");
    merch.className = "tx-mob-merch";
    merch.textContent = tx.merchant_name || tx.raw_description || "Transaction";
    merchWrap.append(merch);

    const amt = document.createElement("span");
    amt.className = `tx-mob-amt num ${Number(tx.amount_usd || 0) > 0 ? "text-ok" : ""}`;
    amt.textContent = fmtExactUsd(tx.amount_usd, Number(tx.amount_usd || 0) > 0);
    top.append(merchWrap, amt);

    const bot = document.createElement("span");
    bot.className = "tx-mob-bot";
    const meta = document.createElement("span");
    meta.className = "tx-mob-meta num";
    meta.textContent = `${formatShortTxDate(tx.tx_date)} · ${tx.account_name || ""}`;

    const badges = document.createElement("span");
    badges.className = "tx-mob-badges";

    if (isSplit) {
      const spPill = document.createElement("span");
      spPill.className = "pill pill-accent";
      spPill.textContent = `Split · ${txSplits.length}`;
      badges.append(spPill);
    } else {
      if (tx.entity_scope === "llc") {
        const llcPill = document.createElement("span");
        llcPill.className = "pill pill-llc";
        llcPill.textContent = lbl;
        badges.append(llcPill);
      }
      if (tx.is_one_off) {
        const ooPill = document.createElement("span");
        ooPill.className = "pill pill-warm";
        ooPill.textContent = "One-off";
        badges.append(ooPill);
      }
      if (tx.flow_kind === "expense" || tx.flow_kind === "refund") {
        if (tx.category_name) {
          const catTag = document.createElement("span");
          catTag.className = "tx-mob-cat-tag";
          const dot = document.createElement("span");
          dot.className = "tx-mob-dot";
          dot.style.background = tx.category_color || "var(--accent)";
          const txt = document.createElement("span");
          txt.textContent = tx.category_name;
          catTag.append(dot, txt);
          badges.append(catTag);
        } else {
          const unc = document.createElement("span");
          unc.className = "pill pill-warm";
          unc.textContent = "Uncategorized";
          badges.append(unc);
        }
      } else {
        const flowPill = document.createElement("span");
        flowPill.className = "pill";
        flowPill.textContent = formatBadgeLabel(tx.transfer_subtype || tx.flow_kind);
        badges.append(flowPill);
      }
    }

    bot.append(meta, badges);
    card.append(top, bot);
    list.append(card);
  }
}

// ── Tab 2: Transactions Ledger ────────────────────────────────────────────────

export function syncTxSortHeaders() {
  const table = $("tx-table");
  if (!table) return;
  table.querySelectorAll("thead th .sort-btn").forEach((btn) => {
    const col = btn.dataset.sort;
    const th = btn.closest("th");
    const active = col === state.txSort.by;
    btn.classList.toggle("is-sorted", active);
    btn.classList.toggle("is-sorted-asc", active && state.txSort.dir === "asc");
    if (th) {
      th.setAttribute("aria-sort", active ? (state.txSort.dir === "asc" ? "ascending" : "descending") : "none");
    }
    btn.querySelector("svg")?.remove();
    btn.append(tbIcon("chevron-down", "sm"));
  });
}

export function getTxSortLabel() {
  const { by, dir } = state.txSort;
  if (by === "amount") return dir === "desc" ? "Largest Outflows" : "Largest Inflows";
  if (by === "date") return dir === "desc" ? "Newest First" : "Oldest First";
  if (by === "merchant") return dir === "asc" ? "Merchant A–Z" : "Merchant Z–A";
  if (by === "account") return dir === "asc" ? "Account A–Z" : "Account Z–A";
  if (by === "category") return dir === "asc" ? "Category A–Z" : "Category Z–A";
  if (by === "flow") return dir === "asc" ? "Flow A–Z" : "Flow Z–A";
  return "";
}

function buildTxCategoryFilterOptions() {
  const opts = [
    { value: "", label: "All Categories", tag: "", color: "var(--muted)", keywords: "all categories clear reset" },
    { value: "__uncategorized__", label: "Uncategorized Only", tag: "Filter", color: "var(--warm)", keywords: "uncategorized none missing blank" },
  ];
  for (const c of state.categories) {
    opts.push({
      value: c.id,
      label: c.name,
      tag: scopeLabel(c.entity_scope),
      color: c.color || "var(--accent)",
      keywords: `${c.name} ${c.slug} ${c.entity_scope} ${scopeLabel(c.entity_scope)}`.toLowerCase(),
    });
  }
  return opts;
}

export function syncTxCategoryFilterPicker() {
  const slot = $("tx-category-filter-slot");
  if (!slot) return;
  controllers.txCategoryFilterPicker = createCategoryPicker({
    options: buildTxCategoryFilterOptions(),
    value: state.txFilters.category_id || "",
    ariaLabel: "Filter by category",
    onChange: (newVal) => {
      state.txFilters.category_id = newVal;
      actions.refreshTransactions();
    },
  });
  slot.replaceChildren(controllers.txCategoryFilterPicker);
}

export function syncTxBulkCategoryPicker() {
  const slot = $("tx-bulk-cat-slot");
  if (!slot) return;
  const prev = controllers.txBulkCategoryPicker?.getValue?.() || "";
  controllers.txBulkCategoryPicker = createCategoryPicker({
    options: buildCategoryPickerOptions(state.scope === "llc" ? "llc" : "personal", { valueKey: "id", includeBlank: true }),
    value: prev,
    ariaLabel: "Bulk category",
  });
  slot.replaceChildren(controllers.txBulkCategoryPicker);
}

export function syncTxBulkBar() {
  const bar = $("tx-bulk-bar");
  const selectAll = $("tx-select-all");
  const count = state.selectedTxIds.size;
  if (bar) {
    bar.hidden = count === 0;
    $("tx-bulk-count").textContent = `${count} selected`;
    const totalEl = $("tx-bulk-total");
    if (totalEl) {
      if (count > 0) {
        let outflows = 0;
        let inflows = 0;
        for (const tx of state.transactions || []) {
          if (!state.selectedTxIds.has(tx.id)) continue;
          const amt = Number(tx.amount_usd || 0);
          if (amt < 0) outflows += -amt;
          else if (amt > 0) inflows += amt;
        }
        totalEl.hidden = false;
        if (outflows > 0 && inflows === 0) {
          totalEl.textContent = `${fmtExactUsd(outflows)} Total`;
        } else if (inflows > 0 && outflows === 0) {
          totalEl.textContent = `+${fmtExactUsd(inflows)} Inflow`;
        } else {
          const netSpend = outflows - inflows;
          totalEl.textContent = `Net ${fmtExactUsd(netSpend)} (${fmtExactUsd(outflows)} Out · +${fmtExactUsd(inflows)} In)`;
        }
      } else {
        totalEl.hidden = true;
        totalEl.textContent = "";
      }
    }
  }
  if (selectAll) {
    const visibleIds = (state.transactions || []).map((t) => t.id);
    const allChecked = visibleIds.length > 0 && visibleIds.every((id) => state.selectedTxIds.has(id));
    selectAll.checked = allChecked;
    selectAll.indeterminate = count > 0 && !allChecked;
  }
}

export async function runBulkTxUpdate(patch, label) {
  const ids = [...state.selectedTxIds];
  if (!ids.length) return;
  try {
    const res = await api("/api/transactions/bulk-update", {
      method: "POST",
      body: { tx_ids: ids, ...patch },
    });
    state.selectedTxIds.clear();
    await actions.refreshAll({ preserveTxScroll: true });
    const updated = Number(res.updated_count || 0);
    const skipped = Number(res.skipped_split_count || 0);
    if (skipped > 0 && updated === 0) {
      showToast(
        `Skipped ${skipped} split transaction${skipped === 1 ? "" : "s"} — edit split rows individually via Edit Split.`,
        { tone: "warm" },
      );
    } else if (skipped > 0) {
      showToast(
        `${label} (${updated} transaction${updated === 1 ? "" : "s"}; skipped ${skipped} split row${skipped === 1 ? "" : "s"} — edit individually).`,
        { tone: "warm" },
      );
    } else {
      showToast(`${label} (${updated} transaction${updated === 1 ? "" : "s"}).`, { tone: "ok" });
    }
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

export function renderTransactionsTable() {
  syncTxSortHeaders();

  // Sync filter dropdowns & searchable category pickers (scoped to active entity scope, incl. archived)
  const acctSel = $("tx-account-filter");
  const matchesScope = (a) => state.scope === "combined" || a.entity_scope === state.scope;
  const scopedActive = state.accounts.filter(matchesScope);
  const scopedArchived = (state.archivedAccounts || []).filter(matchesScope);
  const validAcctIds = new Set([...scopedActive, ...scopedArchived].map((a) => a.id));
  if (state.txFilters.account_id && !validAcctIds.has(state.txFilters.account_id)) {
    state.txFilters.account_id = "";
  }
  const curAcct = state.txFilters.account_id;
  acctSel.replaceChildren(new Option("All Accounts", ""));
  for (const a of scopedActive) {
    acctSel.append(new Option(`${a.name} (${scopeLabel(a.entity_scope)})`, a.id));
  }
  if (scopedArchived.length > 0) {
    const grp = document.createElement("optgroup");
    grp.label = "Archived Accounts";
    for (const a of scopedArchived) {
      grp.append(new Option(`${a.name} (${scopeLabel(a.entity_scope)} · Archived)`, a.id));
    }
    acctSel.append(grp);
  }
  acctSel.value = curAcct;

  syncTxCategoryFilterPicker();
  syncTxBulkCategoryPicker();
  syncMobileFilterBadge();

  const tbody = $("tx-tbody");
  tbody.replaceChildren();
  const rows = state.transactions || [];
  const total = state.txTotalCount || rows.length;
  const countStr = total > rows.length
    ? `Showing ${rows.length.toLocaleString()} of ${total.toLocaleString()} transactions`
    : `Showing ${rows.length.toLocaleString()} transaction${rows.length === 1 ? "" : "s"}`;
  const sortSuffix = state.txSort.by !== "date" || state.txSort.dir !== "desc"
    ? ` · Sorted by ${getTxSortLabel()}`
    : "";
  const windowLabel = state.txFilters.month
    ? formatMonthLabel(state.txFilters.month)
    : (state.overview?.timeframe_label || "");
  const smartInfo = parseSmartTxSearch(state.txFilters.search, llcLabel());
  const smartSuffix = smartInfo.tokens.length ? ` · Smart: ${smartInfo.tokens.join(", ")}` : "";
  const queuedTxs = (state.pendingOfflineActions || []).filter((a) => a.kind === "create_transaction");
  const queuedSuffix = queuedTxs.length ? ` · +${queuedTxs.length} queued offline` : "";
  $("tx-count-caption").textContent = `${countStr} (${windowLabel})${sortSuffix}${smartSuffix}${queuedSuffix}`;

  const monthChip = $("tx-month-chip");
  if (monthChip) {
    if (state.txFilters.month) {
      monthChip.hidden = false;
      const monthLabel = document.createElement("span");
      monthLabel.textContent = formatMonthLabel(state.txFilters.month);
      monthChip.replaceChildren(monthLabel, tbIcon("close", "sm"));
    } else {
      monthChip.hidden = true;
    }
  }

  const isMobileTx =
    typeof window !== "undefined" && Boolean(window.matchMedia?.("(max-width: 700px)")?.matches);
  if (isMobileTx) {
    renderMobileTransactionsList(rows, queuedTxs);
    syncTxBulkBar();
    return;
  }
  $("tx-mobile-list")?.replaceChildren();

  // S2: Live filtered ledger totals strip (accurate across all matched rows, beyond 500-row page cap)
  const totalsStrip = $("tx-totals-strip");
  if (totalsStrip) {
    totalsStrip.replaceChildren();
    const s = state.txSummary;
    if (s && s.total_count > 0) {
      totalsStrip.hidden = false;
      const addChip = (label, value, extraClass = "") => {
        const chip = document.createElement("span");
        chip.className = `tx-total-chip${extraClass ? ` ${extraClass}` : ""}`;
        const lab = document.createElement("span");
        lab.className = "tx-total-chip-label";
        lab.textContent = label;
        const val = document.createElement("span");
        val.textContent = value;
        chip.append(lab, val);
        totalsStrip.append(chip);
      };
      const fk = state.txFilters.flow_kind;
      if (fk === "tax" || fk === "transfer" || fk === "income") {
        if (s.outflows_usd > 0) addChip("Outflows", fmtExactUsd(s.outflows_usd));
        if (s.inflows_usd > 0) addChip("Inflows", `+${fmtExactUsd(s.inflows_usd)}`, "tx-total-chip-inflow");
        if (s.outflows_usd > 0 && s.inflows_usd > 0) {
          addChip("Net", fmtExactUsd(s.net_cashflow_usd, true));
        }
      } else {
        addChip("Net Spend", fmtExactUsd(s.net_spend_usd));
        if (s.expense_count > 0) addChip("Avg", fmtExactUsd(s.avg_expense_usd));
        if (s.inflows_usd > 0) addChip("Inflows", `+${fmtExactUsd(s.inflows_usd)}`, "tx-total-chip-inflow");
      }
    } else {
      totalsStrip.hidden = true;
    }
  }

  const loadMoreBar = $("tx-load-more-bar");
  if (loadMoreBar) {
    const remaining = Math.max(0, total - rows.length);
    loadMoreBar.hidden = remaining === 0;
    if (remaining > 0) {
      $("tx-load-more-info").textContent = `${remaining.toLocaleString()} more transaction${remaining === 1 ? "" : "s"} in this view`;
      $("tx-load-more-btn").textContent = `Load ${Math.min(500, remaining)} more`;
    }
  }

  // Render optimistic queued offline manual transactions at top of ledger
  for (const qItem of queuedTxs) {
    const p = qItem.payload || {};
    const tr = document.createElement("tr");
    tr.className = "tx-row-queued";

    const tdSel = document.createElement("td");
    tdSel.className = "col-sel";
    tdSel.dataset.label = "Select";
    tdSel.textContent = "⏳";

    const tdDate = document.createElement("td");
    tdDate.dataset.label = "Date";
    tdDate.className = "num tx-date-td";
    tdDate.textContent = p.tx_date || "";

    const tdMerch = document.createElement("td");
    tdMerch.dataset.label = "Merchant";
    const mBox = document.createElement("div");
    mBox.className = "tx-merchant-cell";
    const mHead = document.createElement("div");
    mHead.className = "tx-merch-head";
    const mTitle = document.createElement("span");
    mTitle.className = "tx-merch-name";
    mTitle.textContent = p.merchant_name || "Queued transaction";
    const badge = document.createElement("span");
    badge.className = "pill pill-queued";
    badge.textContent = "Queued Offline";
    mHead.append(mTitle, badge);
    mBox.append(mHead);
    if (p.memo) {
      const mNote = document.createElement("span");
      mNote.className = "tx-raw";
      mNote.textContent = p.memo;
      mBox.append(mNote);
    }
    tdMerch.append(mBox);

    const tdAcct = document.createElement("td");
    tdAcct.dataset.label = "Account";
    tdAcct.textContent = p._account_name || "Account";

    const tdCat = document.createElement("td");
    tdCat.dataset.label = "Category";
    tdCat.textContent = p._category_name || "Uncategorized";

    const tdFlow = document.createElement("td");
    tdFlow.dataset.label = "Flow & Scope";
    const fMeta = [formatBadgeLabel(p.flow_kind || "expense"), scopeLabel(p.entity_scope || "personal")];
    if (p.is_one_off) fMeta.push("One-off");
    tdFlow.textContent = fMeta.join(" · ");

    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Amount";
    tdAmt.className = `num col-amt ${Number(p.amount_usd || 0) >= 0 ? "amt-pos" : "amt-neg"}`;
    tdAmt.textContent = fmtExactUsd(p.amount_usd || 0, true);

    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn btn-ghost btn-sm text-danger";
    rmBtn.textContent = "Remove";
    rmBtn.addEventListener("click", async () => {
      await removeOfflineActions([qItem.client_id]);
      await refreshPendingOfflineActions();
      renderTransactionsTable();
      showToast("Removed queued transaction.");
    });
    tdAct.append(rmBtn);

    tr.append(tdSel, tdDate, tdMerch, tdAcct, tdCat, tdFlow, tdAmt, tdAct);
    tbody.append(tr);
  }

  if (!rows.length && !queuedTxs.length) {
    syncTxBulkBar();
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 8;
    td.className = "muted";
    td.textContent = "No transactions match the current filters.";
    tr.append(td);
    tbody.append(tr);
    return;
  }

  for (const tx of rows) {
    const tr = document.createElement("tr");
    const txSplits = Array.isArray(tx.splits) ? tx.splits : [];
    const isSplit = Boolean(tx.is_split && txSplits.length >= 2);
    const isExpanded = isSplit && state.expandedSplitTxIds.has(tx.id);
    if (isSplit) tr.classList.add("tx-row-split-parent");

    // Bulk select checkbox
    const tdSel = document.createElement("td");
    tdSel.dataset.label = "Select";
    tdSel.className = "col-sel";
    const rowChk = document.createElement("input");
    rowChk.type = "checkbox";
    rowChk.checked = state.selectedTxIds.has(tx.id);
    rowChk.setAttribute("aria-label", `Select ${tx.merchant_name || tx.raw_description}`);
    rowChk.addEventListener("change", () => {
      if (rowChk.checked) state.selectedTxIds.add(tx.id);
      else state.selectedTxIds.delete(tx.id);
      syncTxBulkBar();
    });
    tdSel.append(rowChk);

    // Date
    const tdDate = document.createElement("td");
    tdDate.dataset.label = "Date";
    tdDate.className = "num tx-date-td";
    tdDate.textContent = tx.tx_date;

    // Merchant & expandable inline memo
    const tdMerch = document.createElement("td");
    tdMerch.dataset.label = "Merchant";
    const mBox = document.createElement("div");
    mBox.className = "tx-merchant-cell";

    const mHead = document.createElement("div");
    mHead.className = "tx-merch-head";
    const mTitle = document.createElement("button");
    mTitle.type = "button";
    mTitle.className = "tx-merch-name tx-merch-btn";
    mTitle.textContent = tx.merchant_name || tx.raw_description;
    mTitle.title = `Inspect full history for ${tx.merchant_name || tx.raw_description}`;
    mTitle.addEventListener("click", () => actions.openMerchantDrilldown(tx));

    mHead.append(mTitle);

    if (isSplit) {
      const splitPill = document.createElement("button");
      splitPill.type = "button";
      splitPill.className = "pill pill-accent tx-split-toggle";
      splitPill.setAttribute("aria-expanded", String(isExpanded));
      splitPill.title = isExpanded ? "Hide split allocations" : "Expand split allocations";
      const spTxt = document.createElement("span");
      spTxt.textContent = `Split · ${txSplits.length}`;
      splitPill.append(spTxt, tbIcon(isExpanded ? "chevron-down" : "chevron-right", "sm"));
      splitPill.addEventListener("click", () => {
        if (state.expandedSplitTxIds.has(tx.id)) {
          state.expandedSplitTxIds.delete(tx.id);
        } else {
          state.expandedSplitTxIds.add(tx.id);
        }
        renderTransactionsTable();
      });
      mHead.append(splitPill);
    } else if (tx.manual_lock) {
      const lockBadge = document.createElement("span");
      lockBadge.className = "pill tx-lock-pill";
      lockBadge.textContent = "Locked";
      lockBadge.title = "Manually edited — merchant rules will not overwrite until released in Inspect or Rule preview";
      mHead.append(lockBadge);
    }

    const noteBtn = document.createElement("button");
    noteBtn.type = "button";
    noteBtn.className = "tx-note-trigger";
    noteBtn.textContent = "+ Note";
    noteBtn.hidden = Boolean(tx.memo);

    mHead.append(noteBtn);

    const mRaw = document.createElement("span");
    mRaw.className = "tx-raw";
    mRaw.textContent = tx.raw_description;
    mRaw.title = tx.raw_description;

    const mAcctSub = document.createElement("span");
    mAcctSub.className = "tx-acct-sub muted";
    mAcctSub.textContent = tx.account_name || "";

    const memoIn = disableAutofill(document.createElement("input"));
    memoIn.className = "tx-memo-input";
    memoIn.value = tx.memo || "";
    memoIn.placeholder = "Add note...";
    memoIn.hidden = !tx.memo;
    memoIn.setAttribute("aria-label", `Memo for ${tx.merchant_name}`);

    noteBtn.addEventListener("click", () => {
      memoIn.hidden = false;
      noteBtn.hidden = true;
      memoIn.focus();
    });
    memoIn.addEventListener("blur", () => {
      if (!memoIn.value.trim()) {
        memoIn.hidden = true;
        noteBtn.hidden = false;
      }
    });
    memoIn.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        memoIn.blur();
      } else if (e.key === "Escape") {
        memoIn.value = tx.memo || "";
        memoIn.blur();
      }
    });
    memoIn.addEventListener("change", async () => {
      const prevMemo = tx.memo || "";
      const nextMemo = memoIn.value;
      try {
        await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { memo: nextMemo } });
        tx.memo = nextMemo;
        showToast(nextMemo.trim() ? "Note saved." : "Note cleared.", {
          onUndo: async () => {
            await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { memo: prevMemo } });
            await actions.refreshAll({ preserveTxScroll: true });
            showToast("Restored previous note.");
          },
        });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });
    mBox.append(mHead, mAcctSub, mRaw, memoIn);
    tdMerch.append(mBox);

    // Account
    const tdAcct = document.createElement("td");
    tdAcct.dataset.label = "Account";
    tdAcct.className = "tx-acct-td";
    tdAcct.textContent = tx.account_name;

    // Category
    const tdCat = document.createElement("td");
    tdCat.dataset.label = "Category";
    if (isSplit) {
      const sumBtn = document.createElement("button");
      sumBtn.type = "button";
      sumBtn.className = "tx-split-cat-summary";
      sumBtn.title = "Edit split allocations";
      const dots = document.createElement("span");
      dots.className = "tx-split-dots";
      const labels = [];
      for (const sp of txSplits) {
        const dot = document.createElement("span");
        dot.className = "swatch";
        dot.style.background = sp.category_color || "var(--muted)";
        dots.append(dot);
        labels.push(
          sp.category_name ||
            (sp.flow_kind && sp.flow_kind !== "expense" ? formatBadgeLabel(sp.flow_kind) : "Uncategorized"),
        );
      }
      const uniqueLabels = [...new Set(labels)];
      const lblSpan = document.createElement("span");
      lblSpan.className = "tx-split-cat-text";
      lblSpan.textContent =
        uniqueLabels.length <= 2
          ? uniqueLabels.join(", ")
          : `${uniqueLabels.slice(0, 2).join(", ")} +${uniqueLabels.length - 2}`;
      sumBtn.append(dots, lblSpan);
      sumBtn.addEventListener("click", () => actions.openSplitDialog(tx));
      tdCat.append(sumBtn);
    } else if (tx.flow_kind === "expense" || tx.flow_kind === "refund") {
      const picker = createCategoryPicker({
        options: buildCategoryPickerOptions(tx.entity_scope, { valueKey: "id", includeBlank: true }),
        value: tx.category_id || "",
        ariaLabel: `Category for ${tx.merchant_name}`,
        onChange: async (newVal, opt, changed) => {
          if (!changed) return;
          const prevCat = tx.category_id || null;
          const prevScope = tx.entity_scope;
          try {
            await api(`/api/transactions/${tx.id}`, {
              method: "PATCH",
              body: { category_id: newVal || null },
            });
            await actions.refreshAll({ preserveTxScroll: true });
            showToast(`Category set to ${opt?.label || "Uncategorized"}.`, {
              onUndo: async () => {
                await api(`/api/transactions/${tx.id}`, {
                  method: "PATCH",
                  body: { category_id: prevCat, entity_scope: prevScope },
                });
                await actions.refreshAll({ preserveTxScroll: true });
                showToast("Reverted category change.");
              },
            });
          } catch (err) {
            showToast(err.message, { tone: "danger" });
          }
        },
      });
      tdCat.append(picker);
    } else {
      const badge = document.createElement("span");
      badge.className = "pill muted";
      badge.textContent = formatBadgeLabel(tx.transfer_subtype || tx.flow_kind);
      tdCat.append(badge);
    }

    // Flow & Scope + One-off toggle (single compact row)
    const tdFlow = document.createElement("td");
    tdFlow.dataset.label = "Flow & Scope";
    const flowWrap = document.createElement("div");
    flowWrap.className = "tx-flow-row";

    if (isSplit) {
      const scopes = [...new Set(txSplits.map((sp) => sp.entity_scope || "personal"))];
      const scPill = document.createElement("span");
      if (scopes.length > 1) {
        scPill.className = "pill pill-llc";
        scPill.textContent = `Personal + ${llcLabel()}`;
      } else {
        scPill.className = `pill ${scopes[0] === "llc" ? "pill-llc" : ""}`;
        scPill.textContent = scopeLabel(scopes[0]);
      }
      const allocNote = document.createElement("span");
      allocNote.className = "muted tx-split-alloc-note";
      allocNote.textContent = "Allocated by line";
      flowWrap.append(scPill, allocNote);
    } else {
      const flowSel = document.createElement("select");
      flowSel.className = "inline-select";
      flowSel.setAttribute("aria-label", `Flow kind for ${tx.merchant_name}`);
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
        const prevFlow = tx.flow_kind;
        const prevCat = tx.category_id || null;
        const nextFlow = flowSel.value;
        try {
          await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { flow_kind: nextFlow } });
          await actions.refreshAll({ preserveTxScroll: true });
          showToast(`Flow changed to ${nextFlow}.`, {
            onUndo: async () => {
              await api(`/api/transactions/${tx.id}`, {
                method: "PATCH",
                body: { flow_kind: prevFlow, category_id: prevCat },
              });
              await actions.refreshAll({ preserveTxScroll: true });
            },
          });
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });

      const scopeBtn = document.createElement("button");
      scopeBtn.type = "button";
      scopeBtn.className = `pill tx-scope-pill ${tx.entity_scope === "llc" ? "pill-llc" : ""}${tx.flow_kind !== "expense" ? " is-non-expense" : ""}`;
      scopeBtn.style.cursor = "pointer";
      scopeBtn.title = `Click to toggle Personal vs. ${llcLabel()}`;
      scopeBtn.textContent = scopeLabel(tx.entity_scope);
      scopeBtn.addEventListener("click", async () => {
        const prevScope = tx.entity_scope;
        const prevCat = tx.category_id || null;
        const next = tx.entity_scope === "llc" ? "personal" : "llc";
        try {
          await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { entity_scope: next } });
          await actions.refreshAll({ preserveTxScroll: true });
          showToast(`Moved to ${scopeLabel(next)}.`, {
            onUndo: async () => {
              await api(`/api/transactions/${tx.id}`, {
                method: "PATCH",
                body: { entity_scope: prevScope, category_id: prevCat },
              });
              await actions.refreshAll({ preserveTxScroll: true });
            },
          });
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });

      const oneOffBtn = document.createElement("button");
      oneOffBtn.type = "button";
      oneOffBtn.className = `pill ${tx.is_one_off ? "pill-warm" : "pill-toggle"}`;
      oneOffBtn.setAttribute("aria-pressed", String(Boolean(tx.is_one_off)));
      oneOffBtn.style.cursor = "pointer";
      oneOffBtn.title = "Flag as One-off / Extraordinary expense";
      oneOffBtn.textContent = tx.is_one_off ? "One-off" : "One-off";
      if (tx.is_one_off) {
        oneOffBtn.replaceChildren(tbIcon("check", "sm"), document.createTextNode("One-off"));
      }
      oneOffBtn.addEventListener("click", async () => {
        const prevOneOff = Boolean(tx.is_one_off);
        try {
          await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { is_one_off: !prevOneOff } });
          await actions.refreshAll({ preserveTxScroll: true });
          showToast(!prevOneOff ? "Flagged as one-off." : "Cleared one-off flag.", {
            onUndo: async () => {
              await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { is_one_off: prevOneOff } });
              await actions.refreshAll({ preserveTxScroll: true });
            },
          });
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });

      flowWrap.append(flowSel);
      if (tx.flow_kind !== "expense") {
        const compactFlow = document.createElement("span");
        compactFlow.className = "pill tx-flow-compact-pill";
        compactFlow.textContent = formatBadgeLabel(tx.flow_kind);
        flowWrap.append(compactFlow);
      }
      flowWrap.append(scopeBtn, oneOffBtn);
    }
    tdFlow.append(flowWrap);

    // Amount
    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Amount";
    tdAmt.className = `num strong tx-amt-td ${tx.amount_usd > 0 ? "text-ok" : ""}`;
    tdAmt.textContent = fmtExactUsd(tx.amount_usd, tx.amount_usd > 0);

    // Actions (single compact row; condenses to overflow trigger under @container <= 1100px)
    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    tdAct.className = "col-act";
    const actWrap = document.createElement("div");
    actWrap.className = "tx-act-row";

    const inlineActs = document.createElement("span");
    inlineActs.className = "tx-act-inline";

    if (Math.abs(Number(tx.amount_usd || 0)) >= 0.01) {
      const splitBtn = document.createElement("button");
      splitBtn.type = "button";
      splitBtn.className = "btn btn-sm";
      splitBtn.title = isSplit ? "Edit split lines for this transaction" : "Split this transaction across categories or scopes";
      splitBtn.textContent = isSplit ? "Edit Split" : "Split";
      splitBtn.addEventListener("click", () => actions.openSplitDialog(tx));
      inlineActs.append(splitBtn);
    }

    const ruleBtn = document.createElement("button");
    ruleBtn.type = "button";
    ruleBtn.className = "btn btn-sm";
    ruleBtn.title = "Save merchant rule from this row";
    ruleBtn.textContent = "Rule";
    ruleBtn.addEventListener("click", () => actions.openRuleDialogFromTx(tx));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger tx-del-btn";
    delBtn.title = "Delete transaction";
    delBtn.setAttribute("aria-label", `Delete ${tx.merchant_name}`);
    delBtn.append(tbIcon("close"));
    delBtn.addEventListener("click", () => deleteTransactionWithConfirm(tx));

    inlineActs.append(ruleBtn, delBtn);

    const moreBtn = document.createElement("button");
    moreBtn.type = "button";
    moreBtn.className = "btn-icon tx-row-more-btn";
    moreBtn.title = "Transaction actions";
    moreBtn.setAttribute("aria-label", `Actions for ${tx.merchant_name || tx.raw_description}`);
    moreBtn.setAttribute("aria-haspopup", "menu");
    moreBtn.setAttribute("aria-controls", "tx-row-actions-popover");
    moreBtn.append(tbIcon("more", "sm"));
    moreBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      openRowActionsPopover(tx, moreBtn);
    });

    actWrap.append(inlineActs, moreBtn);
    tdAct.append(actWrap);

    tr.append(tdSel, tdDate, tdMerch, tdAcct, tdCat, tdFlow, tdAmt, tdAct);
    tbody.append(tr);

    // SPENDING-2: Expandable split child allocation sub-rows
    if (isExpanded) {
      txSplits.forEach((sp, spIdx) => {
        const subTr = document.createElement("tr");
        subTr.className = "tx-split-subrow";

        const sSel = document.createElement("td");
        sSel.className = "col-sel tx-split-sub-gutter";
        sSel.dataset.label = "";

        const sDate = document.createElement("td");
        sDate.className = "num tx-date-td tx-split-sub-idx";
        sDate.dataset.label = "Leg";
        sDate.textContent = `Leg ${spIdx + 1}`;

        const sMerch = document.createElement("td");
        sMerch.dataset.label = "Allocation";
        const sMemoWrap = document.createElement("div");
        sMemoWrap.className = "tx-split-sub-memo";
        const treeBar = document.createElement("span");
        treeBar.className = "tx-split-tree-branch";
        treeBar.setAttribute("aria-hidden", "true");
        const sMemoTxt = document.createElement("span");
        sMemoTxt.textContent = sp.memo || tx.merchant_name || tx.raw_description;
        sMemoWrap.append(treeBar, sMemoTxt);
        sMerch.append(sMemoWrap);

        const sAcct = document.createElement("td");
        sAcct.className = "tx-acct-td muted";
        sAcct.dataset.label = "Parent";
        sAcct.textContent = "Split leg";

        const sCat = document.createElement("td");
        sCat.dataset.label = "Category";
        const catPill = document.createElement("span");
        catPill.className = "pill";
        if (sp.category_color) {
          const dot = document.createElement("span");
          dot.className = "badge-dot";
          dot.style.background = sp.category_color;
          catPill.append(dot);
        }
        const cTxt = document.createElement("span");
        cTxt.textContent =
          sp.category_name ||
          (sp.flow_kind && sp.flow_kind !== "expense" ? formatBadgeLabel(sp.flow_kind) : "Uncategorized");
        catPill.append(cTxt);
        sCat.append(catPill);

        const sFlow = document.createElement("td");
        sFlow.dataset.label = "Flow & Scope";
        const sfWrap = document.createElement("div");
        sfWrap.className = "tx-flow-row";
        const sfFlow = document.createElement("span");
        sfFlow.className = "pill muted";
        sfFlow.textContent = formatBadgeLabel(sp.flow_kind || "expense");
        const sfScope = document.createElement("span");
        sfScope.className = `pill ${sp.entity_scope === "llc" ? "pill-llc" : ""}`;
        sfScope.textContent = scopeLabel(sp.entity_scope);
        sfWrap.append(sfFlow, sfScope);
        if (sp.is_one_off) {
          const sfOne = document.createElement("span");
          sfOne.className = "pill pill-warm";
          sfOne.textContent = "One-off";
          sfWrap.append(sfOne);
        }
        sFlow.append(sfWrap);

        const sAmt = document.createElement("td");
        sAmt.dataset.label = "Amount";
        sAmt.className = `num tx-amt-td ${sp.amount_usd > 0 ? "text-ok" : ""}`;
        sAmt.textContent = fmtExactUsd(sp.amount_usd, sp.amount_usd > 0);

        const sAct = document.createElement("td");
        sAct.dataset.label = "";
        sAct.className = "col-act";

        subTr.append(sSel, sDate, sMerch, sAcct, sCat, sFlow, sAmt, sAct);
        tbody.append(subTr);
      });
    }
  }
  syncTxBulkBar();
}

export function wireTransactionsEvents() {
  $("tx-export-csv-btn").addEventListener("click", () => downloadExport("csv"));
  $("tx-ai-categorize-btn").addEventListener("click", () => actions.launchInlineCategorizer({ autoStart: false }));

  let searchTimer = null;
  $("tx-search").addEventListener("input", (e) => {
    state.txFilters.search = e.target.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => actions.refreshTransactions(), 200);
  });
  $("tx-account-filter").addEventListener("change", (e) => {
    state.txFilters.account_id = e.target.value;
    actions.refreshTransactions();
  });
  $("tx-flow-filter").addEventListener("change", (e) => {
    state.txFilters.flow_kind = e.target.value;
    actions.refreshTransactions();
  });

  let amtTimer = null;
  const onAmountFilterInput = () => {
    state.txFilters.min_amount = $("tx-min-amt").value.trim();
    state.txFilters.max_amount = $("tx-max-amt").value.trim();
    clearTimeout(amtTimer);
    amtTimer = setTimeout(() => actions.refreshTransactions(), 220);
  };
  $("tx-min-amt").addEventListener("input", onAmountFilterInput);
  $("tx-max-amt").addEventListener("input", onAmountFilterInput);
  $("tx-oneoff-only").addEventListener("change", (e) => {
    state.txFilters.only_one_off = e.target.checked;
    actions.refreshTransactions();
  });
  $("tx-reset-filters-btn").addEventListener("click", () => {
    state.txFilters = {
      search: "",
      account_id: "",
      category_id: "",
      flow_kind: "",
      min_amount: "",
      max_amount: "",
      only_one_off: false,
      month: "",
    };
    state.txSort = { by: "date", dir: "desc" };
    $("tx-search").value = "";
    $("tx-account-filter").value = "";
    controllers.txCategoryFilterPicker?.setValue("");
    $("tx-flow-filter").value = "";
    $("tx-min-amt").value = "";
    $("tx-max-amt").value = "";
    $("tx-oneoff-only").checked = false;
    actions.refreshTransactions();
  });

  // Bulk Transactions Selection & Action Bar
  $("tx-select-all").addEventListener("change", (e) => {
    if (e.target.checked) {
      for (const tx of state.transactions || []) state.selectedTxIds.add(tx.id);
    } else {
      state.selectedTxIds.clear();
    }
    renderTransactionsTable();
  });
  $("tx-bulk-apply-cat-btn").addEventListener("click", () => {
    const catId = controllers.txBulkCategoryPicker?.getValue?.() || "";
    runBulkTxUpdate({ category_id: catId || null, triage_reviewed: true }, "Updated category");
  });
  $("tx-bulk-scope-personal-btn").addEventListener("click", () => {
    runBulkTxUpdate({ entity_scope: "personal" }, "Moved to Personal");
  });
  $("tx-bulk-scope-llc-btn").addEventListener("click", () => {
    runBulkTxUpdate({ entity_scope: "llc" }, `Moved to ${llcLabel()}`);
  });
  $("tx-bulk-oneoff-on-btn").addEventListener("click", () => {
    runBulkTxUpdate({ is_one_off: true }, "Flagged as one-off");
  });
  $("tx-bulk-oneoff-off-btn").addEventListener("click", () => {
    runBulkTxUpdate({ is_one_off: false }, "Cleared one-off flag");
  });
  $("tx-bulk-ignore-btn").addEventListener("click", () => {
    runBulkTxUpdate({ flow_kind: "transfer", triage_reviewed: true }, "Marked as Transfer");
  });
  $("tx-bulk-clear-btn").addEventListener("click", () => {
    state.selectedTxIds.clear();
    state.txMobileSelectMode = false;
    renderTransactionsTable();
  });

  // Mobile overflow menu & Filter Bottom Sheet
  $("tx-mobile-more-btn")?.addEventListener("click", (e) => {
    e.stopPropagation();
    openMobileActionsPopover($("tx-mobile-more-btn"));
  });

  const filtersDlg = $("tx-filters-dialog");
  const secFilters = $("tx-secondary-filters");
  const filtersSlot = $("tx-filters-dialog-slot");
  const filterBar = document.querySelector(".tx-filter-bar");

  $("tx-open-filters-btn")?.addEventListener("click", () => {
    if (!filtersDlg) return;
    const sortSel = $("tx-mobile-sort-select");
    if (sortSel) {
      const key = `${state.txSort.by}:${state.txSort.dir}`;
      if ([...sortSel.options].some((o) => o.value === key)) {
        sortSel.value = key;
      }
    }
    if (secFilters && filtersSlot) {
      filtersSlot.append(secFilters);
    }
    openDialog(filtersDlg);
  });

  filtersDlg?.addEventListener("close", () => {
    closeActivePicker({ restoreLabel: true });
    if (secFilters && filterBar) {
      const monthChip = $("tx-month-chip");
      if (monthChip && monthChip.parentElement === filterBar) {
        filterBar.insertBefore(secFilters, monthChip);
      } else {
        filterBar.append(secFilters);
      }
    }
  });

  $("tx-mobile-sort-select")?.addEventListener("change", (e) => {
    const [by, dir] = String(e.target.value || "date:desc").split(":");
    if (by && dir) {
      state.txSort = { by, dir };
      actions.refreshTransactions();
    }
  });

  $("tx-filters-sheet-reset-btn")?.addEventListener("click", () => {
    $("tx-reset-filters-btn")?.click();
    if (filtersDlg) closeDialog(filtersDlg);
  });

  // Transaction Detail / Edit Bottom Sheet
  const editDlg = $("tx-edit-dialog");
  editDlg?.addEventListener("close", () => {
    closeActivePicker({ restoreLabel: true });
    activeEditTx = null;
    editTxCategoryPicker = null;
  });

  $("tx-edit-flow")?.addEventListener("change", (e) => {
    const fk = e.target.value;
    const catField = $("tx-edit-cat-field");
    if (catField) catField.hidden = !(fk === "expense" || fk === "refund");
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-tx-edit-scope]")).forEach((btn) => {
    btn.addEventListener("click", () => {
      const prevVal = editTxCategoryPicker?.getValue?.() || "";
      syncEditScopeButtons(btn.dataset.txEditScope || "personal");
      mountEditCategoryPicker(editTxScope, prevVal);
    });
  });

  const openEditSplit = () => {
    const tx = activeEditTx;
    if (!tx || !editDlg) return;
    closeDialog(editDlg);
    actions.openSplitDialog(tx);
  };
  $("tx-edit-split-btn")?.addEventListener("click", openEditSplit);
  $("tx-edit-open-split-inline-btn")?.addEventListener("click", openEditSplit);

  $("tx-edit-rule-btn")?.addEventListener("click", () => {
    const tx = activeEditTx;
    if (!tx || !editDlg) return;
    closeDialog(editDlg);
    actions.openRuleDialogFromTx(tx);
  });

  $("tx-edit-history-btn")?.addEventListener("click", () => {
    const tx = activeEditTx;
    if (!tx || !editDlg) return;
    closeDialog(editDlg);
    actions.openMerchantDrilldown(tx);
  });

  $("tx-edit-delete-btn")?.addEventListener("click", () => {
    const tx = activeEditTx;
    if (!tx || !editDlg) return;
    closeDialog(editDlg);
    deleteTransactionWithConfirm(tx);
  });

  $("tx-edit-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const tx = activeEditTx;
    if (!tx || !editDlg) return;
    const txSplits = Array.isArray(tx.splits) ? tx.splits : [];
    const isSplit = Boolean(tx.is_split && txSplits.length >= 2);
    const nextMemo = $("tx-edit-memo")?.value ?? "";
    const patch = {};
    const prev = {};

    if (nextMemo !== (tx.memo || "")) {
      patch.memo = nextMemo;
      prev.memo = tx.memo || "";
    }
    if (!isSplit) {
      const nextFlow = $("tx-edit-flow")?.value || tx.flow_kind;
      const nextScope = editTxScope;
      const nextOneOff = Boolean($("tx-edit-oneoff")?.checked);
      const nextCat = (nextFlow === "expense" || nextFlow === "refund")
        ? (editTxCategoryPicker?.getValue?.() || null)
        : null;
      if (nextFlow !== tx.flow_kind) {
        patch.flow_kind = nextFlow;
        prev.flow_kind = tx.flow_kind;
      }
      if (nextScope !== tx.entity_scope) {
        patch.entity_scope = nextScope;
        prev.entity_scope = tx.entity_scope;
      }
      if (nextOneOff !== Boolean(tx.is_one_off)) {
        patch.is_one_off = nextOneOff;
        prev.is_one_off = Boolean(tx.is_one_off);
      }
      if ((nextFlow === "expense" || nextFlow === "refund") && nextCat !== (tx.category_id || null)) {
        patch.category_id = nextCat;
        prev.category_id = tx.category_id || null;
      }
    }

    if (!Object.keys(patch).length) {
      closeDialog(editDlg);
      return;
    }

    try {
      await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: patch });
      closeDialog(editDlg);
      await actions.refreshAll({ preserveTxScroll: true });
      showToast("Transaction updated.", {
        tone: "ok",
        onUndo: async () => {
          await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: prev });
          await actions.refreshAll({ preserveTxScroll: true });
          showToast("Reverted transaction edit.");
        },
      });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  let lastMobileTx =
    typeof window !== "undefined" && Boolean(window.matchMedia?.("(max-width: 700px)")?.matches);
  const onTxResize = rafThrottle(() => {
    const nowMobile = Boolean(window.matchMedia?.("(max-width: 700px)")?.matches);
    if (nowMobile !== lastMobileTx) {
      lastMobileTx = nowMobile;
      renderTransactionsTable();
    }
  });
  window.addEventListener("resize", onTxResize, { passive: true });

  if (!SUPPORTS_POPOVER) {
    document.addEventListener("click", (e) => {
      const target = /** @type {HTMLElement | null} */ (e.target);
      for (const popId of ["tx-row-actions-popover", "tx-mobile-actions-popover"]) {
        const pop = $(popId);
        if (!pop || !pop.classList.contains(":popover-open")) continue;
        if (target && (pop.contains(target) || target.closest?.(".tx-row-more-btn, #tx-mobile-more-btn"))) continue;
        hideActionPopover(pop);
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        hideActionPopover($("tx-row-actions-popover"));
        hideActionPopover($("tx-mobile-actions-popover"));
      }
    });
  }

  $("tx-month-chip").addEventListener("click", () => {
    state.txFilters.month = "";
    actions.refreshTransactions();
  });
  $("tx-load-more-btn").addEventListener("click", () => {
    actions.refreshTransactions({ append: true });
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#tx-table thead .sort-btn")).forEach((btn) => {
    btn.addEventListener("click", () => {
      const col = btn.dataset.sort;
      if (!col) return;
      if (state.txSort.by === col) {
        state.txSort.dir = state.txSort.dir === "desc" ? "asc" : "desc";
      } else {
        state.txSort.by = col;
        state.txSort.dir = (col === "date" || col === "amount") ? "desc" : "asc";
      }
      actions.refreshTransactions();
    });
  });
}
