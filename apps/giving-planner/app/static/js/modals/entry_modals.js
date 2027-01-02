/* Giving Planner — Grant, DAF Contribution, Checkpoint & Grant Slate Modals + Receipt Autofill */

import { attachAutofillPane, closeDialog, flashAutofilled, getEffectiveTimezone, tbIcon } from "toolbox-ui";
import { fmtExactUsd } from "../../charts.js";
import { apiFetch } from "../api.js";
import { $, applyNoAutofill, formatSettlementLag, openModal, resetAutofillCtrl, showToast } from "../dom.js";
import { appHooks, state } from "../state.js";

function localTodayIso() {
  try {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: getEffectiveTimezone(state.suitePrefs),
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date());
  } catch {
    return new Date().toISOString().slice(0, 10);
  }
}

let grantAutofillCtrl = null;
let contribAutofillCtrl = null;

function _syncGrantPaidLagHint() {
  const hint = $("gr-paid-lag-hint");
  if (!hint) return;
  const grantDate = $("gr-date")?.value || "";
  const paidDate = $("gr-paid-date")?.value || "";
  if (!paidDate) {
    hint.hidden = true;
    hint.textContent = "";
    hint.className = "meta-inline num";
    return;
  }
  if (grantDate && paidDate === grantDate) {
    hint.hidden = false;
    hint.textContent = "Settled same day";
    hint.className = "meta-inline num text-ok";
    return;
  }
  const lag = formatSettlementLag(grantDate, paidDate);
  if (!lag) {
    hint.hidden = true;
    hint.textContent = "";
    hint.className = "meta-inline num";
    return;
  }
  hint.hidden = false;
  if (lag.isEarly) {
    hint.textContent = `Paid ${Math.abs(lag.days)}d before grant date`;
    hint.className = "meta-inline num text-warm";
  } else {
    hint.textContent = `${lag.badgeText} settlement lag`;
    hint.className = lag.isSlow ? "meta-inline num text-warm" : "meta-inline num";
  }
}

export function applyExtractedGrantFields(ext) {
  const flashed = [];
  if (ext.org_name) {
    $("gr-org-name").value = ext.org_name;
    flashed.push($("gr-org-name"));
  }
  if (ext.tx_date) {
    $("gr-date").value = ext.tx_date;
    flashed.push($("gr-date"));
  }
  if (ext.amount_usd !== null && ext.amount_usd !== undefined && Number(ext.amount_usd) > 0) {
    $("gr-amount").value = Number(ext.amount_usd).toFixed(2);
    flashed.push($("gr-amount"));
  }
  if (ext.channel && ["daf", "direct", "employer_match"].includes(ext.channel)) {
    $("gr-channel").value = ext.channel;
    flashed.push($("gr-channel"));
  }
  if (ext.designation) {
    $("gr-designation").value = ext.designation;
    flashed.push($("gr-designation"));
  }
  if (ext.memo) {
    $("gr-memo").value = ext.memo;
    flashed.push($("gr-memo"));
  }
  _syncGrantPaidLagHint();
  flashAutofilled(flashed);
  return flashed;
}

export function applyExtractedContribFields(ext) {
  const flashed = [];
  if (ext.tx_date) {
    $("cn-date").value = ext.tx_date;
    flashed.push($("cn-date"));
  }
  const kind =
    ext.asset_kind && ["stock", "etf_fund", "cash", "other"].includes(ext.asset_kind)
      ? ext.asset_kind
      : ext.symbol
        ? "stock"
        : "cash";
  $("cn-asset-kind").value = kind;
  flashed.push($("cn-asset-kind"));
  if (ext.symbol) {
    $("cn-symbol").value = ext.symbol;
    flashed.push($("cn-symbol"));
  }
  if (ext.shares !== null && ext.shares !== undefined && Number(ext.shares) > 0) {
    $("cn-shares").value = ext.shares;
    flashed.push($("cn-shares"));
  }
  if (ext.amount_usd !== null && ext.amount_usd !== undefined && Number(ext.amount_usd) > 0) {
    $("cn-fmv").value = Number(ext.amount_usd).toFixed(2);
    flashed.push($("cn-fmv"));
  }
  if (ext.cost_basis_usd !== null && ext.cost_basis_usd !== undefined && Number(ext.cost_basis_usd) >= 0) {
    $("cn-basis").value = Number(ext.cost_basis_usd).toFixed(2);
    flashed.push($("cn-basis"));
  }
  if (ext.memo) {
    $("cn-memo").value = ext.memo;
    flashed.push($("cn-memo"));
  }
  flashAutofilled(flashed);
  return flashed;
}

export function openGrantModal(grant = null, { defaultOrgName = "", initialMode = "", autofillBanner = "" } = {}) {
  const isEdit = Boolean(grant?.id);
  state.editingGrantId = grant?.id || "";
  $("grant-modal-title").textContent = isEdit ? "Edit Grant" : "Record Grant";
  $("gr-org-name").value = grant?.org_name || defaultOrgName || "";
  $("gr-org-name").disabled = isEdit;
  $("gr-date").value = grant?.grant_date || localTodayIso();
  $("gr-paid-date").value = grant?.paid_date || "";
  $("gr-amount").value = grant?.amount_usd ?? "";
  $("gr-channel").value = grant?.channel || "daf";
  $("gr-status").value = grant?.status || "approved";
  $("gr-recurring").checked = Boolean(grant?.is_recurring);
  $("gr-designation").value = grant?.designation || "";
  $("gr-memo").value = grant?.memo || "";
  _syncGrantPaidLagHint();
  const mode = initialMode || (isEdit ? "manual" : "autofill");
  resetAutofillCtrl(grantAutofillCtrl, { mode, banner: autofillBanner });
  openModal($("grant-modal"), {
    initialFocus: mode === "autofill" ? $("grant-autofill-text") : $("gr-org-name"),
  });
}

export function openContribModal(contrib = null, { initialMode = "", autofillBanner = "" } = {}) {
  const isEdit = Boolean(contrib?.id);
  state.editingContribId = contrib?.id || "";
  $("contrib-modal-title").textContent = isEdit ? "Edit DAF Contribution" : "Log DAF Contribution";
  $("cn-date").value = contrib?.contrib_date || localTodayIso();
  $("cn-asset-kind").value = contrib?.asset_kind || "stock";
  $("cn-symbol").value = contrib?.symbol || "";
  $("cn-shares").value = contrib?.shares ?? "";
  $("cn-fmv").value = contrib?.fmv_usd ?? "";
  $("cn-basis").value = contrib?.cost_basis_usd ?? "";
  $("cn-memo").value = contrib?.memo || "";
  const mode = initialMode || (isEdit ? "manual" : "autofill");
  resetAutofillCtrl(contribAutofillCtrl, { mode, banner: autofillBanner });
  openModal($("contrib-modal"), {
    initialFocus: mode === "autofill" ? $("contrib-autofill-text") : $("cn-symbol"),
  });
}

export function appendSlateItemRow(host, item = {}) {
  const isRecorded = Boolean(item.submitted_grant_id);
  const row = document.createElement("div");
  row.className = `preview-file-card slate-item-row${isRecorded ? " slate-item-recorded" : ""}`;
  row.dataset.itemId = item.id || "";
  row.dataset.submittedGrantId = item.submitted_grant_id || "";

  const top = document.createElement("div");
  top.className = "slate-item-top";

  const orgSel = document.createElement("select");
  orgSel.className = "sl-org";
  orgSel.setAttribute("aria-label", "Organization");
  orgSel.append(new Option("Select organization…", ""));
  for (const o of state.overview?.organizations || []) {
    orgSel.append(new Option(o.name, o.id));
  }
  orgSel.value = item.org_id || "";
  if (isRecorded) orgSel.disabled = true;

  const amtIn = applyNoAutofill(document.createElement("input"));
  amtIn.type = "number";
  amtIn.min = "1";
  amtIn.step = "1";
  amtIn.placeholder = "Amount ($)";
  amtIn.setAttribute("aria-label", "Grant amount in dollars");
  amtIn.className = "sl-amt num";
  amtIn.value = item.amount_usd ?? "";
  if (isRecorded) amtIn.disabled = true;

  if (isRecorded) {
    const recPill = document.createElement("span");
    recPill.className = "tb-badge tb-badge-ok";
    recPill.textContent = "Recorded";
    top.append(orgSel, amtIn, recPill);
  } else {
    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
    rmBtn.setAttribute("aria-label", "Remove slate item");
    rmBtn.append(tbIcon("close"));
    rmBtn.addEventListener("click", () => row.remove());
    top.append(orgSel, amtIn, rmBtn);
  }

  const metaGrid = document.createElement("div");
  metaGrid.className = "slate-item-meta-grid";

  const desIn = applyNoAutofill(document.createElement("input"));
  desIn.type = "text";
  desIn.placeholder = "Designation (to charity)";
  desIn.setAttribute("aria-label", "Designation sent to charity");
  desIn.className = "sl-des";
  desIn.value = item.designation || "";

  const ratIn = applyNoAutofill(document.createElement("input"));
  ratIn.type = "text";
  ratIn.placeholder = "Internal rationale";
  ratIn.setAttribute("aria-label", "Internal rationale");
  ratIn.className = "sl-rat";
  ratIn.value = item.rationale || "";

  metaGrid.append(desIn, ratIn);
  row.append(top, metaGrid);
  host.append(row);
}

export function openSlateModal(slate = null) {
  state.editingSlateId = slate?.id || "";
  $("slate-modal-title").textContent = slate ? "Edit Grant Slate" : "Draft Grant Slate";
  $("sl-title").value = slate?.title || "";
  $("sl-budget").value = slate?.target_budget_usd || "";
  $("sl-notes").value = slate?.notes || "";
  const host = $("sl-items-host");
  host.replaceChildren();
  const items = slate?.items?.length ? slate.items : [{ org_id: "", amount_usd: "", designation: "", rationale: "" }];
  for (const it of items) appendSlateItemRow(host, it);
  openModal($("slate-modal"));
}

export function addOrgToDraftSlate(org) {
  if (!org?.id) return;
  const slates = state.overview?.slates || [];
  const draft = slates.find((s) => s.status === "draft") || null;
  if (draft) {
    const existingItems = (draft.items || []).map((it) => ({ ...it }));
    const alreadyIn = existingItems.some((it) => it.org_id === org.id && !it.submitted_grant_id);
    if (!alreadyIn) {
      existingItems.push({
        org_id: org.id,
        amount_usd: org.typical_grant_usd > 0 ? Math.round(org.typical_grant_usd) : 1000,
        designation: "Where needed most",
        rationale: "",
      });
    }
    openSlateModal({ ...draft, items: existingItems });
  } else {
    openSlateModal({
      id: "",
      title: "Draft Grant Slate",
      target_budget_usd: org.typical_grant_usd > 0 ? Math.round(org.typical_grant_usd) : 1000,
      notes: "",
      items: [
        {
          org_id: org.id,
          amount_usd: org.typical_grant_usd > 0 ? Math.round(org.typical_grant_usd) : 1000,
          designation: "Where needed most",
          rationale: "",
        },
      ],
    });
  }
}

export function wireEntryModalEvents() {
  grantAutofillCtrl = attachAutofillPane($("grant-modal"), {
    endpoint: "/api/extract-receipt",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      const fd = new FormData();
      if (file) fd.append("file", file, file.name || "receipt.png");
      if (text) fd.append("text", text);
      fd.append("entry_kind", "grant");
      return { method: "POST", credentials: "same-origin", body: fd, signal };
    },
    onExtracted: (ext, { setStatus }) => {
      if (
        ext.entry_kind === "contribution" &&
        !ext.org_name &&
        (ext.symbol || ext.shares) &&
        !state.editingGrantId
      ) {
        closeDialog($("grant-modal"));
        openContribModal(
          {
            contrib_date: ext.tx_date,
            asset_kind: ext.asset_kind || (ext.symbol ? "stock" : "cash"),
            symbol: ext.symbol,
            shares: ext.shares,
            fmv_usd: ext.amount_usd,
            cost_basis_usd: ext.cost_basis_usd,
            memo: ext.memo,
          },
          { initialMode: "manual", autofillBanner: "Autofilled DAF contribution — review & save." },
        );
        return [];
      }
      const flashed = applyExtractedGrantFields(ext);
      const bits = [ext.org_name, ext.amount_usd ? fmtExactUsd(ext.amount_usd) : "", ext.tx_date].filter(Boolean);
      setStatus(bits.length ? `Autofilled — review & save (${bits.join(" · ")})` : "Autofilled — review & save.", {
        tone: "ok",
      });
      return flashed;
    },
  });

  contribAutofillCtrl = attachAutofillPane($("contrib-modal"), {
    endpoint: "/api/extract-receipt",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      const fd = new FormData();
      if (file) fd.append("file", file, file.name || "confirmation.png");
      if (text) fd.append("text", text);
      fd.append("entry_kind", "contribution");
      return { method: "POST", credentials: "same-origin", body: fd, signal };
    },
    onExtracted: (ext, { setStatus }) => {
      const flashed = applyExtractedContribFields(ext);
      const bits = [
        ext.symbol || ext.asset_kind,
        ext.amount_usd ? fmtExactUsd(ext.amount_usd) : "",
        ext.tx_date,
      ].filter(Boolean);
      setStatus(bits.length ? `Autofilled — review & save (${bits.join(" · ")})` : "Autofilled — review & save.", {
        tone: "ok",
      });
      return flashed;
    },
  });

  /** @type {Array<[string, () => any]>} */
  const autofillBindings = [
    ["grant-autofill-text", () => grantAutofillCtrl],
    ["contrib-autofill-text", () => contribAutofillCtrl],
  ];
  autofillBindings.forEach(([taId, getCtrl]) => {
    $(taId)?.addEventListener("keydown", (e) => {
      if (e.isComposing || e.keyCode === 229) return;
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        getCtrl()?.runExtract();
      }
    });
  });

  $("receipt-file-input").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    const scanBtn = $("scan-receipt-btn");
    const scanLbl = scanBtn?.querySelector("span");
    if (scanBtn) scanBtn.disabled = true;
    if (scanLbl) scanLbl.textContent = "Scanning…";
    try {
      const ext = await apiFetch("/api/extract-receipt", { method: "POST", body: fd });
      if (ext.entry_kind === "contribution") {
        openContribModal(
          {
            contrib_date: ext.tx_date,
            symbol: ext.symbol,
            shares: ext.shares,
            fmv_usd: ext.amount_usd,
            cost_basis_usd: ext.cost_basis_usd,
            memo: ext.memo,
            asset_kind: ext.asset_kind || (ext.symbol ? "stock" : "cash"),
          },
          { initialMode: "manual", autofillBanner: `Autofilled from ${file.name} — review & save.` },
        );
      } else {
        openGrantModal(null, {
          initialMode: "manual",
          autofillBanner: `Autofilled from ${file.name} — review & save.`,
        });
        applyExtractedGrantFields(ext);
      }
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    } finally {
      if (scanBtn) scanBtn.disabled = false;
      if (scanLbl) scanLbl.textContent = "Scan";
      e.target.value = "";
    }
  });

  $("scan-receipt-btn")?.addEventListener("click", () => {
    $("receipt-file-input")?.click();
  });

  $("add-grant-btn").addEventListener("click", () => openGrantModal(null));
  $("add-contrib-btn").addEventListener("click", () => openContribModal(null));
  $("add-checkpoint-btn").addEventListener("click", () => {
    $("ck-date").value = localTodayIso();
    $("ck-balance").value = "";
    $("ck-notes").value = "";
    openModal($("checkpoint-modal"));
  });
  $("new-slate-btn").addEventListener("click", () => openSlateModal(null));
  $("sl-add-item-btn").addEventListener("click", () => appendSlateItemRow($("sl-items-host")));

  $("gr-date").addEventListener("change", _syncGrantPaidLagHint);
  $("gr-paid-date").addEventListener("change", _syncGrantPaidLagHint);
  $("gr-paid-date").addEventListener("input", _syncGrantPaidLagHint);

  $("grant-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {
      org_name: $("gr-org-name").value.trim(),
      grant_date: $("gr-date").value,
      paid_date: $("gr-paid-date").value || "",
      amount_usd: Number($("gr-amount").value),
      channel: $("gr-channel").value,
      status: $("gr-status").value,
      is_recurring: Boolean($("gr-recurring").checked),
      designation: $("gr-designation").value.trim(),
      memo: $("gr-memo").value.trim(),
    };
    try {
      if (state.editingGrantId) {
        await apiFetch(`/api/grants/${state.editingGrantId}`, { method: "PATCH", body });
      } else {
        await apiFetch("/api/grants", { method: "POST", body });
      }
      closeDialog($("grant-modal"));
      await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
  });

  $("contrib-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {
      contrib_date: $("cn-date").value,
      asset_kind: $("cn-asset-kind").value,
      symbol: $("cn-symbol").value.trim().toUpperCase(),
      shares: $("cn-shares").value ? Number($("cn-shares").value) : null,
      fmv_usd: Number($("cn-fmv").value),
      cost_basis_usd: $("cn-basis").value !== "" ? Number($("cn-basis").value) : null,
      memo: $("cn-memo").value.trim(),
    };
    try {
      if (state.editingContribId) {
        await apiFetch(`/api/contributions/${state.editingContribId}`, { method: "PATCH", body });
      } else {
        await apiFetch("/api/contributions", { method: "POST", body });
      }
      closeDialog($("contrib-modal"));
      await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
  });

  $("checkpoint-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiFetch("/api/daf-checkpoints", {
        method: "POST",
        body: {
          as_of_date: $("ck-date").value,
          balance_usd: Number($("ck-balance").value),
          notes: $("ck-notes").value.trim(),
        },
      });
      closeDialog($("checkpoint-modal"));
      await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
  });

  $("slate-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const items = [];
    $("sl-items-host").querySelectorAll(".slate-item-row").forEach((row) => {
      const oid = row.querySelector(".sl-org").value;
      const amt = Number(row.querySelector(".sl-amt").value || 0);
      const des = (row.querySelector(".sl-des")?.value || "").trim();
      const rat = (row.querySelector(".sl-rat")?.value || "").trim();
      const itemId = row.dataset.itemId || undefined;
      if (oid && amt > 0) {
        items.push({ item_id: itemId, org_id: oid, amount_usd: amt, designation: des, rationale: rat });
      }
    });
    const body = {
      title: $("sl-title").value.trim(),
      target_budget_usd: Number($("sl-budget").value || 0),
      notes: $("sl-notes").value.trim(),
      items,
    };
    try {
      if (state.editingSlateId) {
        await apiFetch(`/api/slates/${state.editingSlateId}`, { method: "PUT", body });
      } else {
        await apiFetch("/api/slates", { method: "POST", body });
      }
      closeDialog($("slate-modal"));
      await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
  });
}
