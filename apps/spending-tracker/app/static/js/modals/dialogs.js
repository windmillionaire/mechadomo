import { attachAutofillPane, closeDialog, focusIfFinePointer, openDialog, tbIcon } from "toolbox-ui";
import { fmtExactUsd } from "../../charts.js";
import { api, tzHeaders } from "../api.js";
import { $, flashAutofilled, llcLabel, localIsoDate, scopeLabel, showToast } from "../dom.js";
import { parseNaturalLanguageTx } from "../nl_parser.js";
import { enqueueOfflineAction, refreshPendingOfflineActions } from "../offline.js";
import { buildCategoryPickerOptions, closeActivePicker, createCategoryPicker } from "../picker.js";
import { actions, controllers, state } from "../state.js";

// ── Modals: Account, Category, Rule Workbench & Manual Transaction ────────────

let ruleMatchType = "contains";
let rulePreviewTimer = null;
let rulePreviewEpoch = 0;
let rulePreviewAbort = null;
let ruleUnlockedAny = false;

/**
 * Set or clear an accessible inline field validation message (`aria-invalid` + dynamic `aria-describedby`).
 * @param {HTMLElement | null} inputEl
 * @param {string} message
 * @returns {boolean} True when invalid.
 */
function setFieldError(inputEl, message = "") {
  if (!inputEl) return false;
  const errId = inputEl.dataset?.error || "";
  const errEl = errId ? $(errId) : null;
  const bad = Boolean(message);
  inputEl.classList.toggle("is-invalid", bad);
  inputEl.setAttribute("aria-invalid", bad ? "true" : "false");
  if (errEl) {
    errEl.textContent = message || "";
    errEl.hidden = !bad;
  }
  if (errId) {
    const ids = (inputEl.getAttribute("aria-describedby") || "")
      .split(/\s+/)
      .filter((id) => id && id !== errId);
    if (bad) ids.push(errId);
    if (ids.length) inputEl.setAttribute("aria-describedby", ids.join(" "));
    else inputEl.removeAttribute("aria-describedby");
  }
  return bad;
}

/** @param {HTMLFormElement | null} formEl */
function clearFormErrors(formEl) {
  if (!formEl) return;
  for (const el of /** @type {NodeListOf<HTMLElement>} */ (formEl.querySelectorAll("[data-error]"))) {
    setFieldError(el, "");
  }
}

/** @param {HTMLFormElement | null} formEl */
function wireLiveErrorClearing(formEl) {
  if (!formEl) return;
  const clearIfInvalid = (e) => {
    const el = /** @type {HTMLElement | null} */ (e.target);
    if (el?.dataset?.error && el.classList.contains("is-invalid")) {
      setFieldError(el, "");
    }
  };
  formEl.addEventListener("input", clearIfInvalid);
  formEl.addEventListener("change", clearIfInvalid);
}

const MATCH_TYPE_HINTS = {
  contains: "Case-insensitive substring match against bank description or merchant.",
  exact: "Case-insensitive exact match against the full merchant name or description.",
  regex: "Safe regular expression (case-insensitive). Nested quantifiers are blocked.",
};

function parseRuleOneOffSelect(val) {
  if (val === "true") return true;
  if (val === "false") return false;
  return null;
}

function readRuleFormPayload() {
  const rawPrio = Number($("rule-priority-input")?.value);
  const priority = Number.isFinite(rawPrio) ? Math.min(999, Math.max(1, Math.round(rawPrio))) : 100;
  return {
    pattern: ($("rule-pattern-input")?.value || "").trim(),
    match_type: ruleMatchType,
    account_scope: $("rule-acct-scope-input")?.value || "any",
    clean_merchant: ($("rule-clean-input")?.value || "").trim(),
    flow_kind: $("rule-flow-input")?.value || "expense",
    category_id: controllers.ruleCategoryPicker?.getValue?.() || null,
    entity_scope: $("rule-entity-scope-input")?.value || "",
    is_one_off: parseRuleOneOffSelect($("rule-oneoff-input")?.value || ""),
    priority,
    apply_to_existing: Boolean($("rule-apply-existing")?.checked),
  };
}

function setRuleMatchType(nextType) {
  ruleMatchType = ["contains", "exact", "regex"].includes(nextType) ? nextType : "contains";
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-rule-match-type]")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.ruleMatchType === ruleMatchType));
  });
  const helpEl = $("rule-pattern-help");
  if (helpEl) {
    helpEl.textContent = MATCH_TYPE_HINTS[ruleMatchType] || MATCH_TYPE_HINTS.contains;
  }
}

function syncRuleOverridesSummary() {
  const summaryEl = $("rule-overrides-summary");
  if (!summaryEl) return;
  const parts = [];
  const escope = $("rule-entity-scope-input")?.value || "";
  const oneOff = $("rule-oneoff-input")?.value || "";
  const prio = Number($("rule-priority-input")?.value || 100);
  if (escope) parts.push(`Force ${scopeLabel(escope)}`);
  if (oneOff === "true") parts.push("One-off");
  else if (oneOff === "false") parts.push("Baseline");
  if (Number.isFinite(prio) && Math.round(prio) !== 100) parts.push(`P${Math.round(prio)}`);
  summaryEl.textContent = parts.length ? parts.join(" · ") : "Default";
}

function renderRulePreviewEmpty(message) {
  const list = $("rule-preview-list");
  const pills = $("rule-preview-pills");
  const errEl = $("rule-preview-error");
  const totalEl = $("rule-preview-total");
  const statusEl = $("rule-preview-status");
  if (errEl) {
    errEl.hidden = true;
    errEl.textContent = "";
  }
  if (pills) pills.replaceChildren();
  if (totalEl) totalEl.textContent = "";
  if (statusEl) statusEl.textContent = "";
  if (list) {
    list.replaceChildren();
    const p = document.createElement("p");
    p.className = "muted rule-preview-empty";
    p.textContent = message;
    list.append(p);
  }
}

function describeRuleTargetState(snap) {
  const parts = [snap.category_name || "Uncategorized"];
  if (snap.entity_scope === "llc") parts.push(llcLabel());
  if (snap.is_one_off) parts.push("One-off");
  return parts.join(" · ");
}

function renderRulePreviewResult(res) {
  const errEl = $("rule-preview-error");
  const pills = $("rule-preview-pills");
  const list = $("rule-preview-list");
  const totalEl = $("rule-preview-total");
  const statusEl = $("rule-preview-status");
  const submitBtn = $("rule-submit-btn");

  if (!res || !list || !pills) return;

  if (!res.valid) {
    if (errEl) {
      errEl.hidden = false;
      errEl.textContent = res.error || "Invalid pattern.";
    }
    pills.replaceChildren();
    list.replaceChildren();
    if (totalEl) totalEl.textContent = "";
    if (statusEl) statusEl.textContent = "Fix pattern error to save.";
    if (submitBtn) submitBtn.disabled = true;
    return;
  }

  if (errEl) {
    errEl.hidden = true;
    errEl.textContent = "";
  }
  if (submitBtn) submitBtn.disabled = false;

  if (totalEl) {
    totalEl.textContent = res.matched_count > 0 ? `${fmtExactUsd(res.matched_total_usd)} matched` : "";
  }

  pills.replaceChildren();
  const mkPill = (text, cls = "pill") => {
    const sp = document.createElement("span");
    sp.className = `${cls} num`;
    sp.textContent = text;
    return sp;
  };
  pills.append(mkPill(`${res.matched_count} matched`, "pill"));
  pills.append(
    mkPill(
      `${res.will_change_count} will update`,
      res.will_change_count > 0 ? "pill pill-ok" : "pill",
    ),
  );
  if (res.locked_count > 0) {
    pills.append(mkPill(`${res.locked_count} locked skipped`, "pill pill-warm"));
  }

  if (statusEl) {
    statusEl.textContent = res.matched_count === 0
      ? "Will apply to future imports."
      : `${res.will_change_count} unlocked row${res.will_change_count === 1 ? "" : "s"} will update on save.`;
  }

  list.replaceChildren();
  const samples = res.samples || [];
  if (!samples.length) {
    const p = document.createElement("p");
    p.className = "muted rule-preview-empty";
    p.textContent = "No existing transactions match this pattern yet. Saving will still apply to future CSV imports.";
    list.append(p);
    return;
  }

  for (const row of samples) {
    const isLocked = Boolean(row.manual_lock || row.is_split);
    const card = document.createElement("div");
    card.className = `rule-preview-row${isLocked ? " is-locked" : (row.will_change ? " will-change" : "")}`;

    const top = document.createElement("div");
    top.className = "rule-preview-row-top";

    const left = document.createElement("div");
    left.className = "rule-preview-row-main";
    const nameEl = document.createElement("strong");
    nameEl.textContent = row.merchant_name || row.raw_description;
    const metaEl = document.createElement("div");
    metaEl.className = "muted rule-preview-row-meta num";
    metaEl.textContent = `${row.tx_date} · ${row.account_name}`;
    left.append(nameEl, metaEl);

    const amtEl = document.createElement("span");
    amtEl.className = `num strong ${row.amount_usd > 0 ? "text-ok" : ""}`;
    amtEl.textContent = fmtExactUsd(row.amount_usd, row.amount_usd > 0);
    top.append(left, amtEl);

    const bottom = document.createElement("div");
    bottom.className = "rule-preview-row-diff";

    if (isLocked) {
      const lockPill = document.createElement("span");
      lockPill.className = "pill pill-warm";
      lockPill.textContent = row.is_split ? "Split (Skipped)" : "Manual Lock";
      bottom.append(lockPill);

      const curSpan = document.createElement("span");
      curSpan.className = "muted";
      curSpan.textContent = describeRuleTargetState(row.current);
      bottom.append(curSpan);

      if (!row.is_split && row.manual_lock) {
        const unlockBtn = document.createElement("button");
        unlockBtn.type = "button";
        unlockBtn.className = "btn btn-sm rule-release-lock-btn";
        unlockBtn.textContent = "Release Lock";
        unlockBtn.title = "Release manual lock so rules can classify this transaction";
        unlockBtn.addEventListener("click", async () => {
          unlockBtn.disabled = true;
          try {
            await api(`/api/transactions/${encodeURIComponent(row.id)}`, {
              method: "PATCH",
              body: { manual_lock: false },
            });
            ruleUnlockedAny = true;
            await runRulePreviewNow();
          } catch (err) {
            unlockBtn.disabled = false;
            showToast(err.message, { tone: "danger" });
          }
        });
        bottom.append(unlockBtn);
      }
    } else if (row.will_change) {
      const before = document.createElement("span");
      before.className = "pill";
      before.textContent = describeRuleTargetState(row.current);
      const after = document.createElement("span");
      after.className = "pill pill-ok";
      after.textContent = describeRuleTargetState(row.proposed);
      bottom.append(before, tbIcon("arrow-right", "sm"), after);
    } else {
      const same = document.createElement("span");
      same.className = "pill";
      same.textContent = describeRuleTargetState(row.current);
      const note = document.createElement("span");
      note.className = "muted";
      note.textContent = $("rule-apply-existing")?.checked ? "No change" : "Preview only (retroactive off)";
      bottom.append(same, note);
    }

    card.append(top, bottom);
    list.append(card);
  }

  if (res.matched_count > samples.length) {
    const more = document.createElement("div");
    more.className = "muted rule-preview-more num";
    more.textContent = `Showing first ${samples.length} of ${res.matched_count.toLocaleString()} matched rows.`;
    list.append(more);
  }
}

async function runRulePreviewNow() {
  const dlg = $("rule-dialog");
  if (!dlg || !dlg.open) return;

  const payload = readRuleFormPayload();
  syncRuleOverridesSummary();

  const submitBtn = $("rule-submit-btn");
  if (payload.pattern.length < 2) {
    if (submitBtn) submitBtn.disabled = false;
    renderRulePreviewEmpty("Type at least 2 characters to preview matching transactions.");
    return;
  }

  rulePreviewEpoch += 1;
  const epoch = rulePreviewEpoch;
  if (rulePreviewAbort) {
    rulePreviewAbort.abort();
    rulePreviewAbort = null;
  }
  const ac = new AbortController();
  rulePreviewAbort = ac;

  const statusEl = $("rule-preview-status");
  if (statusEl) statusEl.textContent = "Checking matches…";

  try {
    const res = await api("/api/rules/preview", {
      method: "POST",
      body: payload,
      signal: ac.signal,
    });
    if (epoch !== rulePreviewEpoch) return;
    renderRulePreviewResult(res);
  } catch (err) {
    if (err?.name === "AbortError" || epoch !== rulePreviewEpoch) return;
    renderRulePreviewEmpty(err?.message || "Preview unavailable.");
  }
}

function scheduleRulePreview(delayMs = 180) {
  clearTimeout(rulePreviewTimer);
  syncRuleOverridesSummary();
  if (delayMs <= 0) {
    runRulePreviewNow();
    return;
  }
  rulePreviewTimer = setTimeout(() => {
    runRulePreviewNow();
  }, delayMs);
}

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
    onChange: () => scheduleRulePreview(0),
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
  const notesIn = $("acc-notes-input");
  if (notesIn) notesIn.value = acc?.notes || "";
  const archRow = $("acc-archived-row");
  const archIn = $("acc-archived-input");
  if (archRow) archRow.hidden = !acc;
  if (archIn) archIn.checked = Boolean(acc?.archived);
  clearFormErrors($("account-form"));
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
  clearFormErrors($("category-form"));
  openDialog($("category-dialog"));
}

export function openDeleteCategoryDialog(cat) {
  $("delete-cat-id-input").value = cat.id;
  $("delete-cat-title").textContent = `Delete "${cat.name}"?`;
  $("delete-cat-body").textContent = "";
  $("delete-cat-body").hidden = true;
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
  ruleUnlockedAny = false;
  $("rule-id-input").value = r.id || "";
  $("rule-dialog-title").textContent = "Edit Merchant Rule";
  $("rule-pattern-input").value = r.pattern || "";
  $("rule-clean-input").value = r.clean_merchant || "";
  $("rule-acct-scope-input").value = r.account_scope || "any";
  $("rule-flow-input").value = r.flow_kind || "expense";
  setRuleMatchType(r.match_type || "contains");

  const escope = r.entity_scope || "";
  const oneOffVal = r.is_one_off === true ? "true" : (r.is_one_off === false ? "false" : "");
  const prio = Number.isFinite(Number(r.priority)) ? Math.round(Number(r.priority)) : 100;
  $("rule-entity-scope-input").value = escope;
  $("rule-oneoff-input").value = oneOffVal;
  $("rule-priority-input").value = String(prio);
  $("rule-apply-existing").checked = true;

  const disc = $("rule-overrides-disclosure");
  if (disc) {
    disc.open = Boolean(escope || oneOffVal !== "" || prio !== 100);
  }
  syncRuleOverridesSummary();

  const pickerScope = escope || r.account_scope || "personal";
  mountRuleCategoryPicker(pickerScope, r.category_id || "");
  clearFormErrors($("rule-form"));
  openDialog($("rule-dialog"));
  scheduleRulePreview(0);
}

export function openRuleDialogFromTx(tx) {
  ruleUnlockedAny = false;
  $("rule-id-input").value = "";
  $("rule-dialog-title").textContent = "Add Merchant Rule";
  $("rule-pattern-input").value = tx ? (tx.merchant_key || tx.merchant_name || "") : "";
  $("rule-clean-input").value = tx ? (tx.merchant_name || "") : "";
  $("rule-acct-scope-input").value = tx ? (tx.entity_scope || "any") : "any";
  $("rule-flow-input").value = tx ? (tx.flow_kind || "expense") : "expense";
  setRuleMatchType("contains");

  $("rule-entity-scope-input").value = "";
  $("rule-oneoff-input").value = "";
  $("rule-priority-input").value = "100";
  $("rule-apply-existing").checked = true;
  const disc = $("rule-overrides-disclosure");
  if (disc) disc.open = false;
  syncRuleOverridesSummary();

  mountRuleCategoryPicker(tx?.entity_scope || "personal", tx?.category_id || "");
  clearFormErrors($("rule-form"));
  openDialog($("rule-dialog"));
  if ($("rule-pattern-input").value.trim().length >= 2) {
    scheduleRulePreview(0);
  } else {
    renderRulePreviewEmpty("Type at least 2 characters to preview matching transactions.");
  }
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
  clearFormErrors($("transaction-form"));
  controllers.txAutofillCtrl?.reset();
  controllers.txAutofillCtrl?.open({ mode: "autofill" });
  focusIfFinePointer($("tx-nl-input"));
}

export function wireDialogEvents() {
  wireLiveErrorClearing($("transaction-form"));
  wireLiveErrorClearing($("account-form"));
  wireLiveErrorClearing($("category-form"));
  wireLiveErrorClearing($("rule-form"));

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
    clearFormErrors($("transaction-form"));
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
    const setInlineErr = (id, msg) => {
      const el = $(id);
      const errId = el?.dataset?.error || "";
      const errEl = errId ? $(errId) : null;
      const bad = Boolean(msg);
      el?.classList?.toggle?.("is-invalid", bad);
      el?.setAttribute?.("aria-invalid", bad ? "true" : "false");
      if (errEl) {
        errEl.textContent = msg || "";
        errEl.hidden = !bad;
      }
      if (el?.getAttribute && el?.setAttribute && errId) {
        const ids = (el.getAttribute("aria-describedby") || "")
          .split(/\s+/)
          .filter((x) => x && x !== errId);
        if (bad) ids.push(errId);
        if (ids.length) el.setAttribute("aria-describedby", ids.join(" "));
        else el.removeAttribute?.("aria-describedby");
      }
      return bad ? el : null;
    };
    const dateVal = String($("tx-add-date")?.value || "").trim();
    const accountId = String($("tx-add-account")?.value || "").trim();
    const merchantVal = String($("tx-add-merchant")?.value || "").trim();
    const rawAmt = Math.abs(Number($("tx-add-amount")?.value || 0));
    const firstBad = [
      setInlineErr("tx-add-date", dateVal ? "" : "Select a transaction date."),
      setInlineErr("tx-add-account", accountId ? "" : "Select an account."),
      setInlineErr("tx-add-merchant", merchantVal ? "" : "Enter a merchant or payee."),
      setInlineErr("tx-add-amount", Number.isFinite(rawAmt) && rawAmt > 0 ? "" : "Enter a positive amount."),
    ].find(Boolean);
    if (firstBad) {
      firstBad.focus?.();
      return;
    }
    const fkind = $("tx-add-flow").value;
    const signedAmt = (fkind === "income" || fkind === "refund") ? rawAmt : -rawAmt;
    const categoryId = controllers.txAddCategoryPicker?.getValue?.() || null;
    const owner = state.user?.id || "";
    const txPayload = {
      client_id: crypto.randomUUID(),
      account_id: accountId,
      tx_date: dateVal,
      merchant_name: merchantVal,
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
    await actions.refreshAll({ preserveTxScroll: true }).catch(() => {
      showToast("Transaction saved. Refresh the ledger to see the latest totals.", { tone: "warm" });
    });
  });

  // Account, Category & Rule dialogs
  $("open-add-account-btn").addEventListener("click", () => openAccountDialog(null));
  $("account-dialog").addEventListener("close", () => {
    $("acc-id-input").value = "";
    clearFormErrors($("account-form"));
  });
  $("account-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const accNameEl = $("acc-name-input");
    const accName = String(accNameEl?.value || "").trim();
    if (setFieldError(accNameEl, accName ? "" : "Enter an account name.")) {
      accNameEl?.focus();
      return;
    }
    const accId = $("acc-id-input").value.trim();
    const payload = {
      name: accName,
      institution: $("acc-inst-input").value,
      account_mask: $("acc-mask-input").value,
      account_type: $("acc-type-input").value,
      entity_scope: $("acc-scope-input").value,
      notes: ($("acc-notes-input")?.value || "").trim(),
    };
    if (accId) {
      payload.archived = Boolean($("acc-archived-input")?.checked);
    }
    try {
      if (accId) {
        await api(`/api/accounts/${encodeURIComponent(accId)}`, { method: "PATCH", body: payload });
      } else {
        await api("/api/accounts", { method: "POST", body: payload });
      }
      $("acc-id-input").value = "";
      closeDialog($("account-dialog"));
      $("account-form").reset();
      await actions.refreshAll();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("open-add-category-btn").addEventListener("click", () => openCategoryDialog(null));
  $("category-dialog").addEventListener("close", () => {
    $("cat-id-input").value = "";
    clearFormErrors($("category-form"));
  });
  $("category-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const catNameEl = $("cat-name-input");
    const catName = String(catNameEl?.value || "").trim();
    if (setFieldError(catNameEl, catName ? "" : "Enter a category name.")) {
      catNameEl?.focus();
      return;
    }
    const catId = $("cat-id-input").value.trim();
    const payload = {
      name: catName,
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
      await actions.refreshAll();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });

  $("open-add-rule-btn").addEventListener("click", () => openRuleDialogFromTx(null));
  $("rule-dialog").addEventListener("close", async () => {
    clearTimeout(rulePreviewTimer);
    if (rulePreviewAbort) {
      rulePreviewAbort.abort();
      rulePreviewAbort = null;
    }
    closeActivePicker({ restoreLabel: true });
    clearFormErrors($("rule-form"));
    $("rule-id-input").value = "";
    if (ruleUnlockedAny) {
      ruleUnlockedAny = false;
      await actions.refreshAll({ preserveTxScroll: true });
    }
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-rule-match-type]")).forEach((btn) => {
    btn.addEventListener("click", () => {
      setRuleMatchType(btn.dataset.ruleMatchType || "contains");
      scheduleRulePreview(0);
    });
  });

  $("rule-pattern-input")?.addEventListener("input", () => scheduleRulePreview(180));
  $("rule-clean-input")?.addEventListener("input", () => scheduleRulePreview(180));
  $("rule-priority-input")?.addEventListener("input", () => scheduleRulePreview(180));
  $("rule-acct-scope-input")?.addEventListener("change", () => scheduleRulePreview(0));
  $("rule-flow-input")?.addEventListener("change", () => scheduleRulePreview(0));
  $("rule-entity-scope-input")?.addEventListener("change", () => scheduleRulePreview(0));
  $("rule-oneoff-input")?.addEventListener("change", () => scheduleRulePreview(0));
  $("rule-apply-existing")?.addEventListener("change", () => scheduleRulePreview(0));

  $("rule-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const patternEl = $("rule-pattern-input");
    const prioEl = $("rule-priority-input");
    const patternVal = String(patternEl?.value || "").trim();
    const rawPrio = Number(prioEl?.value);
    const badPattern = setFieldError(
      patternEl,
      patternVal.length >= 2 ? "" : "Enter a match pattern (at least 2 characters).",
    );
    const badPrio = setFieldError(
      prioEl,
      Number.isFinite(rawPrio) && rawPrio >= 1 && rawPrio <= 999 ? "" : "Enter a priority between 1 and 999.",
    );
    if (badPattern || badPrio) {
      if (badPrio && !badPattern) {
        const disc = $("rule-overrides-disclosure");
        if (disc) disc.open = true;
      }
      (badPattern ? patternEl : prioEl)?.focus();
      return;
    }
    const ruleId = $("rule-id-input").value.trim();
    const payload = readRuleFormPayload();
    try {
      if (ruleId) {
        await api(`/api/rules/${encodeURIComponent(ruleId)}`, { method: "PATCH", body: payload });
      } else {
        await api("/api/rules", { method: "POST", body: payload });
      }
      ruleUnlockedAny = false;
      $("rule-id-input").value = "";
      closeDialog($("rule-dialog"));
      await actions.refreshAll();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });
}
