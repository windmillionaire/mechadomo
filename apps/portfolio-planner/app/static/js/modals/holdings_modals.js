/* Account, Holding (with AI Autofill pane & ticker lookup), Look-Through Classify, and Snapshot Diff dialogs. */

import {
  attachAutofillPane,
  closeDialog,
  flashAutofilled,
  focusIfFinePointer,
  openDialog,
  scrollIntoViewSafe,
  tbIcon,
} from "toolbox-ui";
import { fmtUsd } from "../../charts.js";
import { api, tzHeaders } from "../api.js";
import { $, confirmAction, el, formatSourceTypeLabel, makeUiIcon, showToast } from "../dom.js";
import { parseQuickPasteRows } from "../quick_paste.js";
import { actions, state } from "../state.js";

let holdingAutofillCtrl = null;

const holdingAutofillState = {
  lastPastedHtml: "",
};

function showHoldingAutofillBanner(message) {
  const banner = $("hld-autofill-banner");
  const txt = $("hld-autofill-banner-text");
  if (txt) txt.textContent = message || "Autofilled — review & save";
  if (banner) banner.hidden = false;
}

function clearHoldingAutofillState() {
  holdingAutofillState.lastPastedHtml = "";
  holdingAutofillCtrl?.reset?.();
  if ($("hld-autofill-banner")) $("hld-autofill-banner").hidden = true;
}

function setHoldingDialogMode(mode, { focusTarget = null } = {}) {
  holdingAutofillCtrl?.setMode(mode === "manual" ? "manual" : "autofill", { animate: false });
  if (focusTarget) {
    requestAnimationFrame(() => focusIfFinePointer(focusTarget));
  }
}

export function prefillHoldingModalFromRow(row) {
  if (!row) return [];
  const filled = [];
  if (row.ticker) {
    $("hld-ticker").value = row.ticker;
    state.lastLookupTicker = row.ticker;
    filled.push($("hld-ticker"));
  }
  if (row.name) {
    $("hld-name").value = row.name;
    filled.push($("hld-name"));
  }
  if (row.shares != null && Number.isFinite(Number(row.shares))) {
    $("hld-shares").value = String(row.shares);
    filled.push($("hld-shares"));
  }
  if (row.price_usd != null && Number.isFinite(Number(row.price_usd))) {
    $("hld-price").value = String(row.price_usd);
    filled.push($("hld-price"));
  }
  if (row.market_value_usd != null && Number.isFinite(Number(row.market_value_usd))) {
    $("hld-value").value = String(row.market_value_usd);
    filled.push($("hld-value"));
  }
  if (row.cost_basis_usd != null && Number.isFinite(Number(row.cost_basis_usd))) {
    $("hld-basis").value = String(row.cost_basis_usd);
    filled.push($("hld-basis"));
  }
  if (row.rebalance_policy === "attrition_only" || row.rebalance_policy === "normal") {
    $("hld-rebalance-policy").value = row.rebalance_policy;
    filled.push($("hld-rebalance-policy"));
  }
  if (row.daf_priority != null) {
    $("hld-daf-priority").checked = Boolean(row.daf_priority);
  }
  if (row.is_cash != null) {
    $("hld-is-cash").checked = Boolean(row.is_cash);
  }
  if (row.has_short_term_lots != null) {
    $("hld-short-term").checked = Boolean(row.has_short_term_lots);
  }
  if (row.notes != null && $("hld-notes")) {
    $("hld-notes").value = String(row.notes || "");
    if (String(row.notes || "").trim()) filled.push($("hld-notes"));
  }
  filled.forEach((field) => flashAutofilled(field));
  return filled;
}

export function wireHoldingsModals() {
  $("open-add-account-btn").addEventListener("click", () => openAccountDialog(null));
  $("open-add-account-empty").addEventListener("click", () => openAccountDialog(null));

  // Auto-select sensible tax bucket when account type changes
  $("acc-type").addEventListener("change", () => {
    const t = $("acc-type").value;
    if (["roth_ira", "hsa", "529"].includes(t)) $("acc-tax-bucket").value = "tax_free";
    else if (["traditional_ira", "401k", "403b"].includes(t)) $("acc-tax-bucket").value = "tax_deferred";
    else $("acc-tax-bucket").value = "taxable";
  });

  $("account-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("acc-edit-id").value;
    const body = {
      name: $("acc-name").value.trim(),
      institution: $("acc-institution").value.trim(),
      account_mask: $("acc-mask").value.trim(),
      account_type: $("acc-type").value,
      tax_bucket: $("acc-tax-bucket").value,
      is_auto_rebalancing: $("acc-auto-rebalancing").checked,
      notes: $("acc-notes").value.trim(),
    };
    try {
      if (editId) {
        await api(`/api/accounts/${editId}`, { method: "PATCH", body });
        showToast("Account updated.");
      } else {
        await api("/api/accounts", { method: "POST", body });
        showToast("Account added.");
      }
      closeDialog($("account-dialog"), "");
      await actions.refreshOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // Auto-calc value if shares & price entered
  const syncVal = () => {
    const sh = parseFloat($("hld-shares").value);
    const px = parseFloat($("hld-price").value);
    if (Number.isFinite(sh) && Number.isFinite(px) && sh > 0 && px > 0) {
      $("hld-value").value = (sh * px).toFixed(2);
      return true;
    }
    return false;
  };
  $("hld-shares").addEventListener("input", syncVal);
  $("hld-price").addEventListener("input", syncVal);

  // Stage 3: Ticker auto-lookup on blur & explicit Lookup button (non-blocking)
  const runTickerLookup = async ({ force = false } = {}) => {
    const tickerEl = $("hld-ticker");
    const statusEl = $("hld-lookup-status");
    const lookupBtn = $("hld-lookup-btn");
    const raw = (tickerEl?.value || "").trim().toUpperCase().replace(/[^A-Z0-9.-]/g, "");
    if (!raw) {
      if (statusEl) statusEl.textContent = "";
      return;
    }
    if (!force) {
      if ($("hld-is-cash")?.checked) return;
      if (raw === state.lastLookupTicker) return;
      if ($("hld-name").value.trim() && $("hld-price").value.trim()) return;
    }
    state.lastLookupTicker = raw;
    if (statusEl) statusEl.textContent = `Looking up ${raw}...`;
    if (lookupBtn) lookupBtn.disabled = true;
    try {
      const data = await api(`/api/market/quote?ticker=${encodeURIComponent(raw)}`);
      if (!data.available) {
        if (statusEl) statusEl.textContent = data.error || `No quote found for ${raw} — enter manually.`;
        return;
      }
      const updatedFields = [];
      if (data.name && (force || !$("hld-name").value.trim())) {
        $("hld-name").value = data.name;
        updatedFields.push($("hld-name"));
      }
      if (data.price_usd != null && Number.isFinite(Number(data.price_usd)) && (force || !$("hld-price").value.trim())) {
        $("hld-price").value = String(data.price_usd);
        updatedFields.push($("hld-price"));
        if (syncVal()) {
          updatedFields.push($("hld-value"));
        }
      }
      updatedFields.forEach((field) => flashAutofilled(field));
      const parts = [];
      if (data.price_usd != null) parts.push(`$${Number(data.price_usd).toFixed(2)}`);
      if (data.source) parts.push(`via ${data.source}`);
      if (statusEl) {
        statusEl.textContent = parts.length ? `Filled ${raw} (${parts.join(" ")})` : `Matched ${raw}`;
      }
    } catch (err) {
      if (statusEl) statusEl.textContent = `Lookup unavailable (${err.message})`;
    } finally {
      if (lookupBtn) lookupBtn.disabled = false;
    }
  };

  $("hld-ticker")?.addEventListener("blur", () => {
    void runTickerLookup({ force: false });
  });
  $("hld-lookup-btn")?.addEventListener("click", () => {
    void runTickerLookup({ force: true });
  });
  $("hld-ticker")?.addEventListener("paste", (e) => {
    const text = e.clipboardData?.getData("text/plain") || "";
    const html = e.clipboardData?.getData("text/html") || "";
    if (!text.includes("\t") && !/\s+\$?[\d,]/.test(text) && !html.includes("<table")) return;
    const rows = parseQuickPasteRows(text, html);
    if (rows.length > 0) {
      e.preventDefault();
      prefillHoldingModalFromRow(rows[0]);
      showHoldingAutofillBanner(
        rows.length > 1
          ? `Autofilled 1st of ${rows.length} pasted rows — review & save (use Holdings → Quick Paste to stage all rows)`
          : "Autofilled from pasted row — review & save",
      );
    }
  });

  // Canonical [ 🤖 Autofill | Manual ] modal controller inside #holding-dialog (shared toolbox-ui D7)
  const holdingDialog = $("holding-dialog");
  const hldText = $("hld-autofill-text");

  hldText?.addEventListener("input", () => {
    holdingAutofillState.lastPastedHtml = "";
  });
  hldText?.addEventListener("paste", (e) => {
    const html = e.clipboardData?.getData("text/html") || "";
    if (html && /<table\b/i.test(html)) {
      holdingAutofillState.lastPastedHtml = html;
    }
  });

  holdingAutofillCtrl = attachAutofillPane(holdingDialog, {
    endpoint: "/api/holdings/extract-screenshot",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      if (file) {
        const form = new FormData();
        form.append("file", file);
        if (text) form.append("text", text);
        form.append("stage", "false");
        form.append("mode", "single");
        return { method: "POST", credentials: "same-origin", headers: tzHeaders(), body: form, signal };
      }
      return {
        method: "POST",
        credentials: "same-origin",
        headers: tzHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ text, stage: false, mode: "single" }),
        signal,
      };
    },
    onExtracted: (data, { setStatus }) => {
      const holdings = data?.extracted?.holdings || [];
      const rawText = (hldText?.value || "").trim();
      if (!holdings.length) {
        if (rawText) {
          const fallbackRows = parseQuickPasteRows(rawText, holdingAutofillState.lastPastedHtml);
          if (fallbackRows.length > 0) {
            const filled = prefillHoldingModalFromRow(fallbackRows[0]);
            showHoldingAutofillBanner("Autofilled locally — review & save");
            return filled;
          }
        }
        setStatus("No holding details detected — adjust your input or switch to Manual.", { tone: "danger" });
        return [];
      }
      const filled = prefillHoldingModalFromRow(holdings[0]);
      const bannerMsg =
        holdings.length > 1
          ? `Autofilled 1st of ${holdings.length} holdings — review & save (use Holdings → Quick Paste to stage all rows)`
          : "Autofilled — review & save";
      showHoldingAutofillBanner(bannerMsg);
      return filled;
    },
    onError: (err) => {
      const rawText = (hldText?.value || "").trim();
      if (rawText) {
        const fallbackRows = parseQuickPasteRows(rawText, holdingAutofillState.lastPastedHtml);
        if (fallbackRows.length > 0) {
          const filled = prefillHoldingModalFromRow(fallbackRows[0]);
          holdingAutofillCtrl?.setMode("manual");
          showHoldingAutofillBanner("Autofilled locally (offline fallback) — review & save");
          flashAutofilled(filled);
          filled[0]?.focus?.();
          holdingAutofillCtrl?.setStatus?.("");
          return;
        }
      }
      const errMsg = /** @type {{ message?: string } | null} */ (err)?.message;
      holdingAutofillCtrl?.setStatus?.(errMsg || "Extraction failed — try Manual entry.", { tone: "danger" });
    },
  });

  holdingDialog?.addEventListener("close", () => {
    clearHoldingAutofillState();
  });

  $("holding-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("hld-edit-id").value;
    const accId = $("hld-account-id").value;
    const snapId = $("hld-snapshot-id").value;
    const body = {
      ticker: $("hld-ticker").value.trim().toUpperCase(),
      name: $("hld-name").value.trim(),
      shares: $("hld-shares").value === "" ? null : parseFloat($("hld-shares").value),
      price_usd: $("hld-price").value === "" ? null : parseFloat($("hld-price").value),
      market_value_usd: parseFloat($("hld-value").value),
      cost_basis_usd: $("hld-basis").value === "" ? null : parseFloat($("hld-basis").value),
      is_cash: $("hld-is-cash").checked,
      has_short_term_lots: $("hld-short-term").checked,
      rebalance_policy: $("hld-rebalance-policy").value,
      daf_priority: $("hld-daf-priority").checked,
      notes: ($("hld-notes")?.value || "").trim(),
    };
    try {
      if (editId) {
        await api(`/api/holdings/${editId}`, { method: "PATCH", body });
        showToast("Holding updated.");
      } else if (snapId) {
        await api(`/api/snapshots/${snapId}/holdings`, { method: "POST", body });
        showToast("Holding added to latest snapshot.");
      } else {
        await api(`/api/accounts/${accId}/snapshots`, {
          method: "POST",
          body: { holdings: [body] },
        });
        showToast("Created initial snapshot with holding.");
      }
      closeDialog($("holding-dialog"), "");
      await actions.refreshOverview();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("cls-add-split-btn").addEventListener("click", () => {
    addClassifySplitRow("", 0);
    updateClassifySumPill();
  });

  $("cls-normalize-btn")?.addEventListener("click", () => {
    const inputs = Array.from($("cls-splits-rows").querySelectorAll(".cls-split-row input[type='number']"));
    if (!inputs.length) return;
    const vals = inputs.map((inp) => Math.max(0, parseFloat(inp.value) || 0));
    const total = vals.reduce((a, b) => a + b, 0);
    if (total <= 0) {
      const equal = Math.floor(1000 / inputs.length) / 10;
      let rem = 100;
      inputs.forEach((inp, idx) => {
        const v = idx === inputs.length - 1 ? Math.round(rem * 10) / 10 : equal;
        inp.value = String(v);
        rem -= v;
      });
    } else {
      let running = 0;
      inputs.forEach((inp, idx) => {
        if (idx === inputs.length - 1) {
          inp.value = String(Math.max(0, Math.round((100 - running) * 10) / 10));
        } else {
          const scaled = Math.round((vals[idx] / total) * 1000) / 10;
          inp.value = String(scaled);
          running += scaled;
        }
      });
    }
    updateClassifySumPill();
  });

  $("classify-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const rows = Array.from($("cls-splits-rows").querySelectorAll(".cls-split-row"));
    const splits = rows
      .map((r) => ({
        bucket_id: r.querySelector("select").value,
        weight_pct: parseFloat(r.querySelector("input").value),
      }))
      .filter((s) => s.bucket_id && Number.isFinite(s.weight_pct) && s.weight_pct > 0);
    const total = splits.reduce((a, b) => a + b.weight_pct, 0);
    if (Math.abs(total - 100) > 0.5) {
      showToast(`Split weights currently sum to ${total.toFixed(1)}% — adjust to 100%.`, true);
      return;
    }
    const rawEr = $("cls-expense-ratio")?.value?.trim() ?? "";
    const parsedEr = rawEr === "" ? null : parseFloat(rawEr);
    if (rawEr !== "" && (!Number.isFinite(parsedEr) || parsedEr < 0 || parsedEr > 10)) {
      showToast("Expense ratio must be between 0% and 10%.", true);
      return;
    }
    try {
      await api("/api/classifications", {
        method: "PUT",
        body: {
          symbol_key: $("cls-symbol-key").value,
          display_name: $("cls-display-name").value.trim(),
          asset_kind: $("cls-asset-kind").value,
          sector: $("cls-sector").value.trim(),
          expense_ratio_pct: parsedEr,
          splits,
        },
      });
      closeDialog($("classify-dialog"), "");
      await actions.refreshOverview();
      showToast("Saved look-through classification.");
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

/**
 * P7: Account Snapshot History & Diff Inspector ("Compare vs Prior").
 */
export async function openSnapshotsDialog(acc) {
  $("snapshots-dialog-title").textContent = `Snapshot History — ${acc.name}`;
  $("snapshots-dialog-sub").textContent = "Compare holdings across dated statements and interim snapshots.";
  const wrap = $("snapshots-history-wrap");
  const diffWrap = $("snapshots-diff-wrap");
  wrap.replaceChildren(el("p", { className: "muted", textContent: "Loading snapshots..." }));
  if (diffWrap) {
    diffWrap.replaceChildren();
    diffWrap.hidden = true;
  }
  openDialog($("snapshots-dialog"));

  const snapDetailCache = new Map();
  let activeCompareSnapId = "";

  const fetchSnapshotDetail = async (snapId) => {
    if (snapDetailCache.has(snapId)) return snapDetailCache.get(snapId);
    const data = await api(`/api/snapshots/${encodeURIComponent(snapId)}`);
    const snap = data.snapshot;
    snapDetailCache.set(snapId, snap);
    return snap;
  };

  const aggregateHoldingsMap = (holdings) => {
    const map = new Map();
    for (const h of holdings || []) {
      const sym = String(h.ticker || "").trim().toUpperCase();
      const key = String(h.symbol_key || sym || (h.is_cash ? "CASH" : h.name || h.id)).toUpperCase();
      if (!map.has(key)) {
        map.set(key, {
          key,
          ticker: sym || (h.is_cash ? "CASH" : "—"),
          name: h.name || sym || "Cash / Money Market",
          shares: 0,
          hasShares: false,
          value_usd: 0,
          is_cash: Boolean(h.is_cash),
        });
      }
      const rec = map.get(key);
      rec.value_usd += Number(h.market_value_usd || 0);
      if (h.shares != null && Number.isFinite(Number(h.shares))) {
        rec.shares += Number(h.shares);
        rec.hasShares = true;
      }
    }
    return map;
  };

  const fmtSharesDelta = (delta) => {
    if (delta == null || !Number.isFinite(delta)) return "—";
    if (Math.abs(delta) < 0.0005) return "0";
    const s = Math.abs(delta).toLocaleString("en-US", { maximumFractionDigits: 3 });
    return delta > 0 ? `+${s}` : `-${s}`;
  };

  const closeDiff = () => {
    activeCompareSnapId = "";
    if (diffWrap) {
      diffWrap.replaceChildren();
      diffWrap.hidden = true;
    }
    wrap.querySelectorAll("button[data-compare-snap]").forEach((b) => {
      b.setAttribute("aria-expanded", "false");
    });
  };

  const openDiff = async (currMeta, priorMeta) => {
    if (!diffWrap) return;
    if (activeCompareSnapId === currMeta.id && !diffWrap.hidden) {
      closeDiff();
      return;
    }
    activeCompareSnapId = currMeta.id;
    wrap.querySelectorAll("button[data-compare-snap]").forEach((b) => {
      b.setAttribute("aria-expanded", b.dataset.compareSnap === currMeta.id ? "true" : "false");
    });

    diffWrap.hidden = false;
    diffWrap.replaceChildren(
      el("div", { className: "snapshot-diff-panel" }, el("p", { className: "muted", textContent: "Loading snapshot holdings diff..." })),
    );

    try {
      const [currSnap, priorSnap] = await Promise.all([
        fetchSnapshotDetail(currMeta.id),
        priorMeta ? fetchSnapshotDetail(priorMeta.id) : Promise.resolve(null),
      ]);
      if (activeCompareSnapId !== currMeta.id) return;

      const curMap = aggregateHoldingsMap(currSnap.holdings);
      const prevMap = priorSnap ? aggregateHoldingsMap(priorSnap.holdings) : new Map();
      const allKeys = Array.from(new Set([...curMap.keys(), ...prevMap.keys()]));

      const diffRows = allKeys.map((k) => {
        const cur = curMap.get(k) || null;
        const prev = prevMap.get(k) || null;
        const curVal = cur ? cur.value_usd : 0;
        const prevVal = prev ? prev.value_usd : 0;
        const valDelta = curVal - prevVal;
        const curShares = cur?.hasShares ? cur.shares : null;
        const prevShares = prev?.hasShares ? prev.shares : null;
        let shareDelta = null;
        if (cur && prev) {
          if (curShares != null && prevShares != null) shareDelta = curShares - prevShares;
        } else if (cur && !prev) {
          shareDelta = curShares;
        } else if (!cur && prev) {
          shareDelta = prevShares != null ? -prevShares : null;
        }

        let status = "unchanged";
        if (!priorSnap) status = "initial";
        else if (cur && !prev) status = "added";
        else if (!cur && prev) status = "removed";
        else if (shareDelta != null && Math.abs(shareDelta) >= 0.001) status = shareDelta > 0 ? "increased" : "trimmed";
        else if (Math.abs(valDelta) >= 0.5) status = "market";

        return {
          ticker: (cur || prev).ticker,
          name: (cur || prev).name,
          status,
          prevVal,
          curVal,
          valDelta,
          prevShares,
          curShares,
          shareDelta,
        };
      });

      const orderRank = { added: 0, removed: 1, increased: 2, trimmed: 3, market: 4, initial: 5, unchanged: 6 };
      diffRows.sort((a, b) => {
        if (orderRank[a.status] !== orderRank[b.status]) return orderRank[a.status] - orderRank[b.status];
        return Math.abs(b.valDelta) - Math.abs(a.valDelta);
      });

      const statusMeta = (st) =>
        ({
          added: { cls: "pill-ok", label: "Added" },
          removed: { cls: "pill-danger", label: "Removed" },
          increased: { cls: "pill-info", label: "Shares +" },
          trimmed: { cls: "pill-warm", label: "Shares −" },
          market: { cls: "", label: "Market Move" },
          initial: { cls: "pill-info", label: "Initial" },
          unchanged: { cls: "", label: "Unchanged" },
        })[st] || { cls: "", label: st };

      const counts = {
        added: diffRows.filter((r) => r.status === "added").length,
        removed: diffRows.filter((r) => r.status === "removed").length,
        sharesChanged: diffRows.filter((r) => r.status === "increased" || r.status === "trimmed").length,
      };
      const totalDelta = priorSnap
        ? Number(currSnap.computed_total_usd || 0) - Number(priorSnap.computed_total_usd || 0)
        : Number(currSnap.computed_total_usd || 0);

      const tbody = el("tbody");
      for (const r of diffRows) {
        const sm = statusMeta(r.status);
        tbody.append(
          el(
            "tr",
            { className: r.status === "unchanged" ? "row-muted" : "" },
            el(
              "th",
              { scope: "row" },
              el("div", { className: "strong", textContent: r.ticker }),
              el("div", { className: "muted", style: { fontSize: "0.75rem", fontWeight: 400 }, textContent: r.name }),
            ),
            el("td", { "data-label": "Change" }, el("span", { className: `pill ${sm.cls}`, textContent: sm.label })),
            priorSnap ? el("td", { className: "num muted", "data-label": "Prior Value", textContent: r.status === "added" ? "—" : fmtUsd(r.prevVal) }) : null,
            el("td", { className: "num strong", "data-label": priorSnap ? "New Value" : "Value", textContent: r.status === "removed" ? "—" : fmtUsd(r.curVal) }),
            el(
              "td",
              {
                className: `num ${r.shareDelta == null || Math.abs(r.shareDelta) < 0.001 ? "muted" : r.shareDelta > 0 ? "text-ok" : "text-danger"}`,
                "data-label": priorSnap ? "Share Δ" : "Shares",
                textContent: priorSnap
                  ? fmtSharesDelta(r.shareDelta)
                  : r.curShares != null
                    ? Number(r.curShares).toLocaleString("en-US", { maximumFractionDigits: 3 })
                    : "—",
              },
            ),
            priorSnap
              ? el("td", {
                  className: `num strong ${Math.abs(r.valDelta) < 0.5 ? "muted" : r.valDelta > 0 ? "text-ok" : "text-danger"}`,
                  "data-label": "Value Δ",
                  textContent: fmtUsd(r.valDelta, true),
                })
              : null,
          ),
        );
      }

      const currHasReported =
        currSnap.reported_total_usd != null && Number.isFinite(Number(currSnap.reported_total_usd));
      const currRecDiff = currHasReported
        ? Number(currSnap.computed_total_usd || 0) - Number(currSnap.reported_total_usd)
        : 0;
      const currRecPill =
        currSnap.reconciled === false
          ? el("span", {
              className: "pill pill-danger num",
              title: currHasReported
                ? `Computed ${fmtUsd(currSnap.computed_total_usd)} vs reported ${fmtUsd(currSnap.reported_total_usd)}`
                : "Computed holdings total does not match reported statement total",
              textContent: currHasReported
                ? `Unreconciled (${fmtUsd(currRecDiff, true)})`
                : "Unreconciled",
            })
          : el("span", {
              className: "pill pill-ok",
              title: currHasReported
                ? `Matches reported statement total (${fmtUsd(currSnap.reported_total_usd)})`
                : "Computed from recorded holdings",
              textContent: "Reconciled",
            });

      const panel = el(
        "div",
        { className: "snapshot-diff-panel" },
        el(
          "div",
          { className: "row-between" },
          el(
            "div",
            {},
            el("strong", {
              textContent: priorSnap
                ? `Diff: ${currSnap.as_of_date} vs ${priorSnap.as_of_date}`
                : `Snapshot Holdings (${currSnap.as_of_date})`,
            }),
            el(
              "div",
              { className: "row-inline", style: { marginTop: "0.25rem" } },
              currRecPill,
              priorSnap
                ? el("span", {
                    className: `pill num ${totalDelta >= 0 ? "pill-ok" : "pill-danger"}`,
                    textContent: `Net Δ ${fmtUsd(totalDelta, true)}`,
                  })
                : null,
              counts.added > 0 ? el("span", { className: "pill pill-ok num", textContent: `+${counts.added} Added` }) : null,
              counts.removed > 0 ? el("span", { className: "pill pill-danger num", textContent: `-${counts.removed} Removed` }) : null,
              counts.sharesChanged > 0 ? el("span", { className: "pill pill-info num", textContent: `${counts.sharesChanged} Share Δ` }) : null,
            ),
          ),
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm",
            textContent: "Close Diff",
            onClick: closeDiff,
          }),
        ),
        el(
          "div",
          { className: "table-wrapper stackable", tabIndex: 0, role: "region", "aria-label": "Snapshot holdings comparison" },
          el(
            "table",
            {},
            el(
              "thead",
              {},
              el(
                "tr",
                {},
                el("th", { textContent: "Holding" }),
                el("th", { textContent: "Change" }),
                priorSnap ? el("th", { className: "num", textContent: "Prior Value" }) : null,
                el("th", { className: "num", textContent: priorSnap ? "New Value" : "Value" }),
                el("th", { className: "num", textContent: priorSnap ? "Share Δ" : "Shares" }),
                priorSnap ? el("th", { className: "num", textContent: "Value Δ" }) : null,
              ),
            ),
            tbody,
          ),
        ),
      );
      diffWrap.replaceChildren(panel);
      scrollIntoViewSafe(diffWrap, { behavior: "smooth", block: "nearest" });
    } catch (err) {
      diffWrap.replaceChildren(el("div", { className: "snapshot-diff-panel" }, el("p", { className: "text-danger", textContent: err.message })));
    }
  };

  const loadList = async () => {
    closeDiff();
    try {
      const data = await api(`/api/snapshots?account_id=${encodeURIComponent(acc.id)}`);
      const snaps = data.snapshots || [];
      wrap.replaceChildren();
      if (!snaps.length) {
        wrap.append(el("p", { className: "muted", textContent: "No snapshots recorded for this account yet." }));
        return;
      }
      const tbody = el("tbody");
      snaps.forEach((s, idx) => {
        const prior = idx < snaps.length - 1 ? snaps[idx + 1] : null;
        const deltaVsPrior = prior ? Number(s.computed_total_usd || 0) - Number(prior.computed_total_usd || 0) : null;
        const hasReported = s.reported_total_usd != null && Number.isFinite(Number(s.reported_total_usd));
        const recDiff = hasReported ? Number(s.computed_total_usd || 0) - Number(s.reported_total_usd) : 0;
        const isReconciled = s.reconciled !== false;
        const recBadge = isReconciled
          ? el("span", {
              className: "pill pill-ok",
              title: hasReported
                ? `Matches reported statement total (${fmtUsd(s.reported_total_usd)})`
                : "Computed from recorded holdings (no separate statement total reported)",
              textContent: "Reconciled",
            })
          : el(
              "div",
              { className: "snapshot-rec-cell" },
              el("span", {
                className: "pill pill-danger",
                title: hasReported
                  ? `Computed ${fmtUsd(s.computed_total_usd)} vs reported ${fmtUsd(s.reported_total_usd)} (${fmtUsd(recDiff, true)})`
                  : "Computed holdings total does not match reported statement total",
                textContent: "Unreconciled",
              }),
              hasReported
                ? el("span", {
                    className: "muted num",
                    style: { fontSize: "0.74rem" },
                    textContent: `${fmtUsd(recDiff, true)} vs ${fmtUsd(s.reported_total_usd)}`,
                  })
                : null,
            );
        tbody.append(
          el(
            "tr",
            {},
            el(
              "th",
              { scope: "row" },
              el("strong", { className: "num", textContent: s.as_of_date }),
              idx === 0 ? el("span", { className: "pill pill-ok", style: { marginLeft: "0.45rem" }, textContent: "Latest" }) : null,
            ),
            el("td", { "data-label": "Source" }, el("span", { className: "pill", textContent: formatSourceTypeLabel(s.source_type) })),
            el("td", { "data-label": "Reconciliation" }, recBadge),
            el("td", { className: "muted", "data-label": "File / Notes", style: { fontSize: "0.82rem" }, textContent: s.source_filename || s.notes || "—" }),
            el(
              "td",
              { className: "num", "data-label": "Total" },
              el("div", { className: "strong", textContent: fmtUsd(s.computed_total_usd) }),
              deltaVsPrior != null
                ? el("div", {
                    className: deltaVsPrior >= 0 ? "text-ok" : "text-danger",
                    style: { fontSize: "0.75rem" },
                    textContent: `${fmtUsd(deltaVsPrior, true)} vs prior`,
                  })
                : null,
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
                  dataset: { compareSnap: s.id },
                  "aria-expanded": "false",
                  textContent: prior ? "Compare vs Prior" : "View Holdings",
                  onClick: () => void openDiff(s, prior),
                }),
                el("button", {
                  type: "button",
                  className: "btn btn-ghost btn-sm text-danger",
                  textContent: "Delete",
                  onClick: async () => {
                    const ok = await confirmAction({
                      title: `Delete ${s.as_of_date} snapshot?`,
                      body: `Remove this ${s.source_type} snapshot (${fmtUsd(s.computed_total_usd)}) from "${acc.name}"?`,
                      confirmLabel: "Delete Snapshot",
                      danger: true,
                    });
                    if (!ok) return;
                    try {
                      await api(`/api/snapshots/${s.id}`, { method: "DELETE" });
                      snapDetailCache.delete(s.id);
                      await actions.refreshOverview();
                      await loadList();
                      showToast(`Deleted snapshot from ${s.as_of_date}.`);
                    } catch (err) {
                      showToast(err.message, true);
                    }
                  },
                }),
              ),
            ),
          ),
        );
      });
      wrap.append(
        el(
          "div",
          { className: "tb-table-wrapper table-wrapper stackable", tabIndex: 0, role: "region", "aria-label": `${acc.name} snapshot history` },
          el(
            "table",
            {},
            el(
              "thead",
              {},
              el(
                "tr",
                {},
                el("th", { scope: "col", textContent: "As-Of Date" }),
                el("th", { scope: "col", textContent: "Source" }),
                el("th", { scope: "col", textContent: "Reconciliation" }),
                el("th", { scope: "col", textContent: "File / Notes" }),
                el("th", { scope: "col", className: "num", textContent: "Total" }),
                el("th", { scope: "col", className: "actions-col", textContent: "" }),
              ),
            ),
            tbody,
          ),
        ),
      );
    } catch (err) {
      wrap.replaceChildren(el("p", { className: "text-danger", textContent: err.message }));
    }
  };
  await loadList();
}

export function openAccountDialog(acc) {
  $("account-dialog-title").textContent = acc ? "Edit Account" : "Add Account";
  $("acc-edit-id").value = acc ? acc.id : "";
  $("acc-name").value = acc ? acc.name : "";
  $("acc-institution").value = acc ? acc.institution : "";
  $("acc-mask").value = acc ? acc.account_mask : "";
  $("acc-type").value = acc ? acc.account_type : "taxable_brokerage";
  $("acc-tax-bucket").value = acc ? acc.tax_bucket : "taxable";
  $("acc-auto-rebalancing").checked = acc ? Boolean(acc.is_auto_rebalancing) : false;
  $("acc-notes").value = acc ? acc.notes : "";
  openDialog($("account-dialog"), { initialFocus: $("acc-name") });
}

export function openHoldingDialog(h, acc) {
  $("holding-dialog-title").textContent = h ? `Edit ${h.ticker || h.name}` : `Add Holding to ${acc.name}`;
  $("hld-edit-id").value = h ? h.id : "";
  $("hld-account-id").value = acc.id;
  $("hld-snapshot-id").value = acc.latest_snapshot ? acc.latest_snapshot.id : "";
  $("hld-ticker").value = h ? h.ticker : "";
  $("hld-name").value = h ? h.name : "";
  $("hld-shares").value = h && h.shares != null ? h.shares : "";
  $("hld-price").value = h && h.price_usd != null ? h.price_usd : "";
  $("hld-value").value = h ? h.market_value_usd : "";
  $("hld-basis").value = h && h.cost_basis_usd != null ? h.cost_basis_usd : "";
  $("hld-is-cash").checked = h ? Boolean(h.is_cash) : false;
  $("hld-short-term").checked = h ? Boolean(h.has_short_term_lots) : false;
  $("hld-rebalance-policy").value = h ? (h.rebalance_policy || "normal") : "normal";
  $("hld-daf-priority").checked = h ? Boolean(h.daf_priority) : false;
  if ($("hld-notes")) $("hld-notes").value = h ? (h.notes || "") : "";
  state.lastLookupTicker = h && h.ticker ? String(h.ticker).trim().toUpperCase() : "";
  if ($("hld-lookup-status")) $("hld-lookup-status").textContent = "";
  clearHoldingAutofillState();
  setHoldingDialogMode(h ? "manual" : "autofill");
  const focusEl = h ? $("hld-ticker") : $("hld-autofill-text");
  openDialog($("holding-dialog"), { initialFocus: focusEl });
}

function updateClassifySumPill() {
  const pill = $("cls-sum-pill");
  if (!pill) return;
  const rows = Array.from($("cls-splits-rows").querySelectorAll(".cls-split-row input[type='number']"));
  const total = rows.reduce((acc, inp) => acc + (parseFloat(inp.value) || 0), 0);
  const ok = Math.abs(total - 100) <= 0.5;
  pill.className = `pill num ${ok ? "pill-ok" : "pill-warm"}`;
  if (ok) {
    pill.replaceChildren(tbIcon("check", "sm"), el("span", { textContent: `Sum: ${total.toFixed(1)}%` }));
  } else {
    pill.textContent = `Sum: ${total.toFixed(1)}%`;
  }
}

export function openClassifyDialog(h) {
  $("cls-symbol-key").value = h.symbol_key;
  $("cls-display-name").value = h.name || h.ticker || h.symbol_key;
  $("cls-asset-kind").value = h.asset_kind || "etf";
  $("cls-sector").value = h.sector || "";
  if ($("cls-expense-ratio")) {
    $("cls-expense-ratio").value = h.expense_ratio_pct != null ? String(h.expense_ratio_pct) : "";
  }
  const container = $("cls-splits-rows");
  container.replaceChildren();
  const splits = h.splits && h.splits.length ? h.splits : [{ bucket_id: state.overview.leaf_allocations[0]?.id || "", weight_pct: 100 }];
  for (const sp of splits) {
    addClassifySplitRow(sp.bucket_id, sp.weight_pct);
  }
  updateClassifySumPill();
  openDialog($("classify-dialog"));
}

function addClassifySplitRow(bucketId, weightPct) {
  const leaves = state.overview?.leaf_allocations || state.overview?.target_buckets || [];
  const sel = el("select", {});
  for (const b of leaves) {
    sel.append(el("option", { value: b.id, textContent: b.name }));
  }
  if (bucketId) sel.value = bucketId;
  const pctIn = el("input", { type: "number", step: "0.5", min: "0", max: "100", value: weightPct ?? 0, style: { maxWidth: "110px" } });
  pctIn.addEventListener("input", updateClassifySumPill);
  const row = el(
    "div",
    { className: "row-inline cls-split-row" },
    el("div", { style: { flex: "1" } }, sel),
    pctIn,
    el("span", { textContent: "%" }),
    el(
      "button",
      {
        type: "button",
        className: "btn-icon btn-icon-danger",
        "aria-label": "Remove split",
        onClick: () => {
          row.remove();
          updateClassifySumPill();
        },
      },
      makeUiIcon("close"),
    ),
  );
  $("cls-splits-rows").append(row);
}
