import { attachAutofillPane, closeDialog, focusIfFinePointer, openDialog, tbIcon } from "toolbox-ui";
import { fmtExactUsd } from "../../charts.js";
import { api, tzHeaders } from "../api.js";
import { $, flashAutofilled, llcLabel, localIsoDate, scopeLabel, showToast } from "../dom.js";
import { parseNaturalLanguageTx } from "../nl_parser.js";
import { enqueueOfflineAction, refreshPendingOfflineActions } from "../offline.js";
import { buildCategoryPickerOptions, closeActivePicker, createCategoryPicker } from "../picker.js";
import { actions, controllers, state } from "../state.js";

// ── Modals: Account, Category, Rule & Manual Transaction ──────────────────────

export function mountRuleCategoryPicker(entityScope = "personal", value = "") {
  const slot = $("rule-category-picker-slot");
  if (!slot) return;
  const opts = [
    { value: "", label: "(None)", tag: "", color: "var(--muted)", keywords: "none blank clear flow" },
    ...buildCategoryPickerOptions(entityScope === "llc" ? "llc" : "personal", { valueKey: "id", includeBlank: false }),
  ];
  controllers.ruleCategoryPicker = createCategoryPicker({
    options: opts,
    value: value || "",
    ariaLabel: "Rule target category",
  });
  slot.replaceChildren(controllers.ruleCategoryPicker);
}

export function openAccountDialog(acc = null) {
  $("acc-id-input").value = acc?.id || "";
  $("account-dialog-title").textContent = acc ? "Edit Account" : "Add Account";
  const accSub = $("acc-submit-btn");
  if (accSub) (accSub.querySelector("span") || accSub).textContent = acc ? "Update Account" : "Save Account";
  $("acc-name-input").value = acc?.name || "";
  $("acc-inst-input").value = acc?.institution || "Chase";
  $("acc-mask-input").value = acc?.account_mask || "";
  $("acc-type-input").value = acc?.account_type || "checking";
  $("acc-scope-input").value = acc?.entity_scope || "personal";
  openDialog($("account-dialog"));
}

export function openCategoryDialog(cat = null) {
  $("cat-id-input").value = cat?.id || "";
  $("category-dialog-title").textContent = cat ? "Edit Category" : "Add Category";
  const catSub = $("cat-submit-btn");
  if (catSub) (catSub.querySelector("span") || catSub).textContent = cat ? "Save Category" : "Create Category";
  $("cat-name-input").value = cat?.name || "";
  $("cat-scope-input").value = cat?.entity_scope || "personal";
  $("cat-color-input").value = cat?.color || "#7d2e5c";
  openDialog($("category-dialog"));
}

export function openDeleteCategoryDialog(cat) {
  $("delete-cat-id-input").value = cat.id;
  $("delete-cat-title").textContent = `Delete "${cat.name}"?`;
  $("delete-cat-body").textContent = "Choose whether to leave matching transactions Uncategorized or move them to another category.";
  const sel = $("delete-cat-reassign-select");
  sel.replaceChildren(new Option("Leave as Uncategorized", ""));
  for (const other of state.categories) {
    if (other.id === cat.id) continue;
    sel.append(new Option(`${other.name} (${scopeLabel(other.entity_scope)})`, other.id));
  }
  sel.value = "";
  openDialog($("delete-category-dialog"));
}

export function openRuleDialogFromRule(r) {
  $("rule-id-input").value = r.id || "";
  $("rule-dialog-title").textContent = "Edit Merchant Rule";
  $("rule-pattern-input").value = r.pattern || "";
  $("rule-clean-input").value = r.clean_merchant || "";
  $("rule-acct-scope-input").value = r.account_scope || "any";
  $("rule-flow-input").value = r.flow_kind || "expense";
  mountRuleCategoryPicker(r.account_scope || "personal", r.category_id || "");
  openDialog($("rule-dialog"));
}

export function openRuleDialogFromTx(tx) {
  $("rule-id-input").value = "";
  $("rule-dialog-title").textContent = "Add Merchant Rule";
  $("rule-pattern-input").value = tx ? (tx.merchant_key || tx.merchant_name || "") : "";
  $("rule-clean-input").value = tx ? (tx.merchant_name || "") : "";
  $("rule-acct-scope-input").value = tx ? (tx.entity_scope || "any") : "any";
  $("rule-flow-input").value = tx ? (tx.flow_kind || "expense") : "expense";
  mountRuleCategoryPicker(tx?.entity_scope || "personal", tx?.category_id || "");
  openDialog($("rule-dialog"));
}

export function applyExtractedTxToForm(fields, { statusEl = null, sourceLabel = "Quick-Add" } = {}) {
  if (!fields) return [];
  const flashed = [];
  const summaryParts = [];

  if (fields.tx_date && /^\d{4}-\d{2}-\d{2}$/.test(fields.tx_date)) {
    const el = $("tx-add-date");
    el.value = fields.tx_date;
    flashed.push(el);
    summaryParts.push(fields.tx_date);
  }
  if (fields.merchant_name) {
    const el = $("tx-add-merchant");
    el.value = fields.merchant_name;
    flashed.push(el);
    summaryParts.push(fields.merchant_name);
  }
  if (fields.amount_usd !== null && fields.amount_usd !== undefined && Number(fields.amount_usd) > 0) {
    const el = $("tx-add-amount");
    el.value = Number(fields.amount_usd).toFixed(2);
    flashed.push(el);
    summaryParts.push(fmtExactUsd(fields.amount_usd));
  }
  if (fields.flow_kind && ["expense", "tax", "refund", "income", "transfer"].includes(fields.flow_kind)) {
    const el = $("tx-add-flow");
    if (el.value !== fields.flow_kind) {
      el.value = fields.flow_kind;
      flashed.push(el);
    }
  }
  if (fields.entity_scope && ["personal", "llc"].includes(fields.entity_scope)) {
    const scopeEl = $("tx-add-scope");
    if (scopeEl.value !== fields.entity_scope) {
      scopeEl.value = fields.entity_scope;
      flashed.push(scopeEl);
      const acctEl = $("tx-add-account");
      const curAcct = state.accounts.find((a) => a.id === acctEl?.value);
      if (acctEl && curAcct && curAcct.entity_scope !== fields.entity_scope) {
        const matchAcct = state.accounts.find((a) => a.entity_scope === fields.entity_scope);
        if (matchAcct) {
          acctEl.value = matchAcct.id;
          flashed.push(acctEl);
        }
      }
      const slot = $("tx-add-cat-slot");
      controllers.txAddCategoryPicker = createCategoryPicker({
        options: buildCategoryPickerOptions(fields.entity_scope, { valueKey: "id", includeBlank: true }),
        value: "",
        ariaLabel: "Manual transaction category",
      });
      slot.replaceChildren(controllers.txAddCategoryPicker);
    }
  }

  // Resolve category by id or slug
  let catId = fields.category_id || "";
  let catName = fields.category_name || "";
  if (!catId && fields.category_slug) {
    const found = state.categories.find((c) => c.slug === fields.category_slug);
    if (found) {
      catId = found.id;
      catName = found.name;
    }
  }
  if (catId && controllers.txAddCategoryPicker) {
    controllers.txAddCategoryPicker.setValue(catId);
    const pickerInput = controllers.txAddCategoryPicker.querySelector("input");
    if (pickerInput) flashed.push(pickerInput);
    if (catName) summaryParts.push(catName);
  }

  if (fields.memo) {
    const el = $("tx-add-memo");
    el.value = fields.memo;
    flashed.push(el);
  }
  if (typeof fields.is_one_off === "boolean") {
    const el = $("tx-add-oneoff");
    if (fields.is_one_off) {
      el.checked = true;
      summaryParts.push("One-off");
    }
  }

  flashAutofilled(...flashed);
  if (statusEl) {
    statusEl.hidden = false;
    statusEl.textContent = summaryParts.length
      ? `${sourceLabel}: ${summaryParts.join(" · ")}`
      : `${sourceLabel} complete — check details below.`;
  }
  return flashed;
}

export function showTxAutofillBanner(message) {
  const banner = $("tx-autofill-banner");
  if (!banner) return;
  if (!message) {
    banner.hidden = true;
    banner.replaceChildren();
    return;
  }
  banner.replaceChildren();
  const textSpan = document.createElement("span");
  textSpan.textContent = message;
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn-chip-close";
  closeBtn.setAttribute("aria-label", "Dismiss autofill notice");
  closeBtn.append(tbIcon("close", "sm"));
  closeBtn.addEventListener("click", () => {
    banner.hidden = true;
    banner.replaceChildren();
  });
  banner.append(textSpan, closeBtn);
  banner.hidden = false;
}

export function initTxAutofillController() {
  const dlg = $("transaction-dialog");
  if (!dlg || controllers.txAutofillCtrl) return;
  controllers.txAutofillCtrl = attachAutofillPane(dlg, {
    endpoint: "/api/transactions/extract-receipt",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      const scopeVal = $("tx-add-scope")?.value || "personal";
      if (file) {
        const fd = new FormData();
        fd.append("file", file, file.name || "receipt.png");
        if (text) fd.append("text", text);
        fd.append("scope", scopeVal);
        return {
          method: "POST",
          credentials: "same-origin",
          headers: tzHeaders(),
          body: fd,
          signal,
        };
      }
      return {
        method: "POST",
        credentials: "same-origin",
        headers: tzHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ text, scope: scopeVal }),
        signal,
      };
    },
    onExtracted: (data) => {
      const extracted = data?.extracted || {};
      const filled = applyExtractedTxToForm(extracted, { sourceLabel: "Autofilled" });
      const summaryBits = [
        extracted.merchant_name,
        extracted.amount_usd ? fmtExactUsd(extracted.amount_usd) : "",
        extracted.tx_date,
      ].filter(Boolean);
      showTxAutofillBanner(
        summaryBits.length
          ? `Autofilled — review & save (${summaryBits.join(" · ")})`
          : "Autofilled — review & save.",
      );
      return filled;
    },
    onError: () => {
      const rawText = $("tx-nl-input")?.value.trim() || "";
      if (!rawText) return;
      const parsed = parseNaturalLanguageTx(rawText, state.categories, llcLabel());
      const filled = applyExtractedTxToForm(parsed, { sourceLabel: "Autofilled locally" });
      if (filled.length > 0) {
        const label = navigator.onLine
          ? "Autofilled locally (AI unavailable) — review & save."
          : "Autofilled locally (offline) — review & save.";
        controllers.txAutofillCtrl?.setStatus("");
        controllers.txAutofillCtrl?.setMode("manual");
        showTxAutofillBanner(label);
        focusIfFinePointer($("tx-add-merchant"));
      }
    },
  });
}

export function openAddTransactionDialog() {
  if (!state.accounts.length) {
    showToast("Add an account first before entering a manual transaction.", { tone: "warm" });
    actions.switchTab("import");
    return;
  }
  initTxAutofillController();
  const acctSel = $("tx-add-account");
  acctSel.replaceChildren();
  for (const a of state.accounts) {
    acctSel.append(new Option(`${a.name} (${scopeLabel(a.entity_scope)})`, a.id));
  }
  const firstAcct = state.accounts[0];
  $("tx-add-date").value = localIsoDate(0);
  $("tx-add-merchant").value = "";
  $("tx-add-amount").value = "";
  $("tx-add-flow").value = "expense";
  $("tx-add-scope").value = firstAcct?.entity_scope || "personal";
  $("tx-add-memo").value = "";
  $("tx-add-oneoff").checked = false;
  showTxAutofillBanner("");

  const slot = $("tx-add-cat-slot");
  controllers.txAddCategoryPicker = createCategoryPicker({
    options: buildCategoryPickerOptions($("tx-add-scope").value, { valueKey: "id", includeBlank: true }),
    value: "",
    ariaLabel: "Manual transaction category",
  });
  slot.replaceChildren(controllers.txAddCategoryPicker);
  controllers.txAutofillCtrl?.reset();
  controllers.txAutofillCtrl?.open({ mode: "autofill" });
  focusIfFinePointer($("tx-nl-input"));
}

export function wireDialogEvents() {
  // Transaction Entry Modal + Autofill / Manual Toggle (handled by attachAutofillPane)
  $("open-add-tx-btn").addEventListener("click", openAddTransactionDialog);
  $("tx-nl-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      controllers.txAutofillCtrl?.runExtract();
    }
  });
  $("tx-receipt-dropzone")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      $("tx-receipt-file-input")?.click();
    }
  });
  $("transaction-dialog")?.addEventListener("close", () => {
    controllers.txAutofillCtrl?.clearAttachment();
    showTxAutofillBanner("");
  });

  $("tx-add-account").addEventListener("change", (e) => {
    const acc = state.accounts.find((a) => a.id === e.target.value);
    if (acc) {
      $("tx-add-scope").value = acc.entity_scope || "personal";
      const slot = $("tx-add-cat-slot");
      controllers.txAddCategoryPicker = createCategoryPicker({
        options: buildCategoryPickerOptions($("tx-add-scope").value, { valueKey: "id", includeBlank: true }),
        value: "",
        ariaLabel: "Manual transaction category",
      });
      slot.replaceChildren(controllers.txAddCategoryPicker);
    }
  });
  $("tx-add-scope").addEventListener("change", () => {
    const slot = $("tx-add-cat-slot");
    controllers.txAddCategoryPicker = createCategoryPicker({
      options: buildCategoryPickerOptions($("tx-add-scope").value, { valueKey: "id", includeBlank: true }),
      value: "",
      ariaLabel: "Manual transaction category",
    });
    slot.replaceChildren(controllers.txAddCategoryPicker);
  });

  $("transaction-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const rawAmt = Math.abs(Number($("tx-add-amount").value || 0));
    if (!Number.isFinite(rawAmt) || rawAmt <= 0) {
      showToast("Enter a positive amount.", { tone: "warm" });
      return;
    }
    const fkind = $("tx-add-flow").value;
    const signedAmt = (fkind === "income" || fkind === "refund") ? rawAmt : -rawAmt;
    const accountId = $("tx-add-account").value;
    const categoryId = controllers.txAddCategoryPicker?.getValue?.() || null;
    const owner = state.user?.id || "";
    const txPayload = {
      client_id: crypto.randomUUID(),
      account_id: accountId,
      tx_date: $("tx-add-date").value,
      merchant_name: $("tx-add-merchant").value,
      amount_usd: signedAmt,
      flow_kind: fkind,
      entity_scope: $("tx-add-scope").value,
      category_id: categoryId,
      is_one_off: $("tx-add-oneoff").checked,
      memo: $("tx-add-memo").value,
    };

    const enqueueLocally = async () => {
      const acc = state.accounts.find((a) => a.id === accountId);
      const cat = state.categories.find((c) => c.id === categoryId);
      await enqueueOfflineAction("create_transaction", {
        ...txPayload,
        _account_name: acc?.name || "Account",
        _category_name: cat?.name || "",
      }, txPayload.client_id, owner);
      state.offlineMode = true;
      await refreshPendingOfflineActions();
      closeDialog($("transaction-dialog"));
      actions.renderTransactionsTable();
      showToast("Queued offline — will sync automatically when server wakes.", { tone: "warm" });
    };

    if (!navigator.onLine) {
      await enqueueLocally();
      return;
    }

    try {
      await api("/api/transactions", {
        method: "POST",
        headers: actions.queueOwnerHeaders(owner),
        body: txPayload,
      });
    } catch (err) {
      if (err?.isOffline || !navigator.onLine) {
        await enqueueLocally();
        return;
      }
      showToast(err.message, { tone: "danger" });
      return;
    }
    closeDialog($("transaction-dialog"));
    showToast("Manual transaction added.", { tone: "ok" });
    await actions.refreshAll({ preserveTxScroll: true }).catch(() => {
      showToast("Transaction saved. Refresh the ledger to see the latest totals.", { tone: "warm" });
    });
  });

  // Account, Category & Rule dialogs
  $("open-add-account-btn").addEventListener("click", () => openAccountDialog(null));
  $("account-dialog").addEventListener("close", () => {
    $("acc-id-input").value = "";
  });
  $("account-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const accId = $("acc-id-input").value.trim();
    const payload = {
      name: $("acc-name-input").value,
      institution: $("acc-inst-input").value,
      account_mask: $("acc-mask-input").value,
      account_type: $("acc-type-input").value,
      entity_scope: $("acc-scope-input").value,
    };
    try {
      if (accId) {
        await api(`/api/accounts/${encodeURIComponent(accId)}`, { method: "PATCH", body: payload });
      } else {
        await api("/api/accounts", { method: "POST", body: payload });
      }
      $("acc-id-input").value = "";
      closeDialog($("account-dialog"));
      $("account-form").reset();
      showToast(accId ? "Account updated." : "Account created.", { tone: "ok" });
      await actions.refreshAll();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("open-add-category-btn").addEventListener("click", () => openCategoryDialog(null));
  $("category-dialog").addEventListener("close", () => {
    $("cat-id-input").value = "";
  });
  $("category-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const catId = $("cat-id-input").value.trim();
    const payload = {
      name: $("cat-name-input").value,
      entity_scope: $("cat-scope-input").value,
      color: $("cat-color-input").value,
    };
    try {
      if (catId) {
        await api(`/api/categories/${encodeURIComponent(catId)}`, { method: "PATCH", body: payload });
      } else {
        await api("/api/categories", { method: "POST", body: payload });
      }
      $("cat-id-input").value = "";
      closeDialog($("category-dialog"));
      $("category-form").reset();
      showToast(catId ? "Category updated." : "Category created.", { tone: "ok" });
      await actions.refreshAll();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("delete-category-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const catId = $("delete-cat-id-input").value.trim();
    const reassignId = $("delete-cat-reassign-select").value.trim();
    if (!catId) return;
    try {
      const q = reassignId ? `?reassign_to_id=${encodeURIComponent(reassignId)}` : "";
      await api(`/api/categories/${encodeURIComponent(catId)}${q}`, { method: "DELETE" });
      closeDialog($("delete-category-dialog"));
      showToast(reassignId ? "Category deleted and transactions reassigned." : "Category deleted.", { tone: "warm" });
      await actions.refreshAll();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("open-add-rule-btn").addEventListener("click", () => openRuleDialogFromTx(null));
  $("rule-dialog").addEventListener("close", () => {
    closeActivePicker({ restoreLabel: true });
    $("rule-id-input").value = "";
  });
  $("rule-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const ruleId = $("rule-id-input").value.trim();
    const payload = {
      pattern: $("rule-pattern-input").value,
      clean_merchant: $("rule-clean-input").value,
      account_scope: $("rule-acct-scope-input").value,
      flow_kind: $("rule-flow-input").value,
      category_id: controllers.ruleCategoryPicker?.getValue?.() || null,
      apply_to_existing: $("rule-apply-existing").checked,
    };
    try {
      const res = ruleId
        ? await api(`/api/rules/${encodeURIComponent(ruleId)}`, { method: "PATCH", body: payload })
        : await api("/api/rules", { method: "POST", body: payload });
      $("rule-id-input").value = "";
      closeDialog($("rule-dialog"));
      showToast(`${ruleId ? "Rule updated" : "Rule saved"} (updated ${res.reapplied_count || 0} rows).`, { tone: "ok" });
      await actions.refreshAll();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });
}
