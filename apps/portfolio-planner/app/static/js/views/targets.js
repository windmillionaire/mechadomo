/* Targets & Policy tab: target buckets editor, IPS guardrails, review cadence, and life context / outside assets. */

import { focusIfFinePointer, preserveViewportState, tbIcon } from "toolbox-ui";
import { fmtUsd } from "../../charts.js";
import { api } from "../api.js";
import { $, el, makeUiIcon, showToast } from "../dom.js";
import { actions, state } from "../state.js";

/** @type {Set<string>} */
const _expandedBucketIds = new Set();

function bucketTaxLabel(key) {
  return (
    {
      taxable: "Taxable",
      tax_deferred: "Tax-Deferred",
      tax_free: "Tax-Free",
      any: "Any",
    }[key] || "Any"
  );
}

export function setSectionDirty(section, isDirty) {
  state.dirty[section] = Boolean(isDirty);
  const pill = $(`dirty-${section}-pill`);
  const btnMap = {
    targets: $("save-targets-btn"),
    policy: $("save-policy-btn"),
    context: $("save-context-btn"),
  };
  if (pill) pill.hidden = !isDirty;
  const btn = btnMap[section];
  if (btn) btn.classList.toggle("btn-dirty", Boolean(isDirty));
}

export function renderReviewCadenceBar() {
  const rs = state.overview?.review_status;
  const bar = $("review-cadence-bar");
  const pill = $("review-status-pill");
  const textEl = $("review-status-text");
  if (!bar || !rs) return;
  const statusMap = {
    on_track: { cls: "pill-ok", label: `${rs.cadence_label} · On Track` },
    due_soon: { cls: "pill-warm", label: `${rs.cadence_label} · Due Soon` },
    overdue: { cls: "pill-danger", label: `${rs.cadence_label} · Overdue` },
    never_reviewed: { cls: "pill-info", label: `${rs.cadence_label} · Not Logged` },
  };
  const meta = statusMap[rs.status] || { cls: "", label: rs.cadence_label || "Cadence" };
  pill.className = `pill ${meta.cls}`;
  pill.textContent = meta.label;
  const staleNote =
    rs.stale_accounts && rs.stale_accounts.length
      ? ` · ${rs.stale_accounts.length} stale account(s)`
      : "";
  textEl.textContent = `${rs.message}${staleNote}`;
  actions.renderReviewLedger();
}

export function wireTargetsAndPolicy() {
  $("add-bucket-btn").addEventListener("click", () => {
    const tempId = `tmp_bkt_${state.tempBucketSeq++}`;
    state.bucketsDraft.push({
      id: tempId,
      parent_id: null,
      slug: "",
      name: "New Bucket",
      target_pct: 0,
      is_flyer_sleeve: false,
      preferred_tax_bucket: "any",
      proxy_tickers: [],
      color: "#1e663b",
    });
    _expandedBucketIds.add(tempId);
    setSectionDirty("targets", true);
    renderTargetsEditor();
  });

  $("ask-ai-targets-btn").addEventListener("click", () => {
    actions.setAdvisorOpen(true);
    $("advisor-input").value =
      "I want to set up / refine my target asset allocation buckets and Investment Policy rules. Ask me about my rough plan and propose a clean bucket structure I can apply in one click.";
    focusIfFinePointer($("advisor-input"));
  });

  $("save-targets-btn").addEventListener("click", async () => {
    const parentIds = new Set(state.bucketsDraft.map((b) => b.parent_id).filter(Boolean));
    const leafSum = state.bucketsDraft
      .filter((b) => !b.id || !parentIds.has(b.id))
      .reduce((acc, b) => acc + Number(b.target_pct || 0), 0);
    if (Math.abs(leafSum - 100) > 0.25) {
      showToast(`Leaf target buckets currently sum to ${leafSum.toFixed(1)}% (should total 100%).`, true);
      return;
    }
    try {
      await api("/api/targets", { method: "PUT", body: { buckets: state.bucketsDraft } });
      setSectionDirty("targets", false);
      await actions.refreshOverview();
      showToast("Saved target allocation buckets.", { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("policy-form")?.addEventListener("input", () => setSectionDirty("policy", true));
  $("policy-form")?.addEventListener("change", () => setSectionDirty("policy", true));
  $("pol-ips")?.addEventListener("input", () => setSectionDirty("policy", true));

  $("open-checkup-from-targets-btn")?.addEventListener("click", () => {
    actions.openReviewCheckupDialog();
  });

  $("mark-reviewed-btn")?.addEventListener("click", async () => {
    try {
      const res = await api("/api/portfolio/mark-reviewed", {
        method: "POST",
        body: { decision: "Stayed the Course", note: "" },
      });
      if (state.overview) {
        state.overview.policy = res.policy;
        state.overview.review_status = res.review_status;
        if (Array.isArray(res.review_logs)) {
          state.overview.review_logs = res.review_logs;
        }
        actions.renderAllFromOverview();
      }
      showToast("Marked portfolio reviewed today.", { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("apply-suite-rates-btn")?.addEventListener("click", async () => {
    try {
      await api("/api/policy", {
        method: "PATCH",
        body: { sync_suite_tax_rates: true },
      });
      setSectionDirty("policy", false);
      await actions.refreshOverview();
      showToast("Applied Suite tax rate defaults.", { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("save-policy-btn").addEventListener("click", async () => {
    try {
      await api("/api/policy", {
        method: "PATCH",
        body: {
          drift_abs_threshold_pct: parseFloat($("pol-drift-abs").value),
          drift_rel_threshold_pct: parseFloat($("pol-drift-rel").value),
          max_flyer_sleeve_pct: parseFloat($("pol-max-flyer").value),
          max_single_stock_pct: parseFloat($("pol-max-single").value),
          max_sector_pct: parseFloat($("pol-max-sector").value),
          default_ltcg_rate_pct: parseFloat($("pol-ltcg").value),
          default_stcg_rate_pct: parseFloat($("pol-stcg").value),
          min_trade_usd: parseFloat($("pol-min-trade").value),
          review_cadence: $("pol-cadence").value,
          legacy_handling_mode: $("pol-legacy-mode").value,
          whatif_basis: $("pol-whatif-basis").value,
          ips_notes: $("pol-ips").value,
        },
      });
      setSectionDirty("policy", false);
      await actions.refreshOverview();
      showToast("Saved Investment Policy guardrails & tax settings.", { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  ["ctx-age", "ctx-spending", "ctx-income"].forEach((id) => {
    $(id)?.addEventListener("input", () => setSectionDirty("context", true));
  });

  $("add-outside-asset-btn").addEventListener("click", () => {
    state.outsideAssetsDraft.push({
      id: "",
      name: "",
      category: "primary_residence",
      estimated_value_usd: 0,
      debt_usd: 0,
      annual_cashflow_usd: null,
      notes: "",
    });
    setSectionDirty("context", true);
    renderOutsideAssetsEditor();
  });

  $("save-context-btn").addEventListener("click", async () => {
    const rawAge = $("ctx-age").value.trim();
    const rawSpend = $("ctx-spending").value.trim();
    const rawInc = $("ctx-income").value.trim();
    const cleanAssets = state.outsideAssetsDraft
      .filter((a) => (a.name || "").trim().length > 0)
      .map((a) => ({
        id: a.id || "",
        name: (a.name || "").trim(),
        category: a.category || "primary_residence",
        estimated_value_usd: Math.max(0, Number(a.estimated_value_usd) || 0),
        debt_usd: Math.max(0, Number(a.debt_usd) || 0),
        annual_cashflow_usd: a.annual_cashflow_usd === "" || a.annual_cashflow_usd === null ? null : Number(a.annual_cashflow_usd),
        notes: (a.notes || "").trim(),
      }));
    try {
      await api("/api/policy", {
        method: "PATCH",
        body: {
          current_age: rawAge === "" ? null : parseInt(rawAge, 10),
          annual_spending_usd: rawSpend === "" ? null : parseFloat(rawSpend),
          other_annual_income_usd: rawInc === "" ? 0 : parseFloat(rawInc),
          outside_assets: cleanAssets,
        },
      });
      setSectionDirty("context", false);
      await actions.refreshOverview();
      showToast("Saved life context & outside balance sheet.", { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });
}

function updateTargetsSumPill() {
  const parentIds = new Set(state.bucketsDraft.map((b) => b.parent_id).filter(Boolean));
  const sum = state.bucketsDraft
    .filter((b) => !b.id || !parentIds.has(b.id))
    .reduce((acc, b) => acc + Number(b.target_pct || 0), 0);
  const pill = $("targets-sum-pill");
  const ok = Math.abs(sum - 100) <= 0.1;
  pill.className = `pill num ${ok ? "pill-ok" : "pill-warm"}`;
  if (ok) {
    pill.replaceChildren(tbIcon("check", "sm"), el("span", { textContent: `Leaf Sum: ${sum.toFixed(1)}%` }));
  } else {
    pill.textContent = `Leaf Sum: ${sum.toFixed(1)}%`;
  }
}

export function renderTargetsEditor() {
  preserveViewportState($("workspace-main"), _renderTargetsEditorBody, { focusContainer: $("targets-editor-wrap") });
}

function _renderTargetsEditorBody() {
  const wrap = $("targets-editor-wrap");
  wrap.replaceChildren();
  const list = el("div", { className: "bucket-editor-list", role: "region", "aria-label": "Target asset-class buckets" });

  // Ensure every bucket has an ID (persisted or client temp) so parent/child nesting works before first save
  state.bucketsDraft.forEach((b) => {
    if (!b.id) b.id = `tmp_bkt_${state.tempBucketSeq++}`;
  });

  state.bucketsDraft.forEach((b, idx) => {
    const isExpanded = _expandedBucketIds.has(b.id);
    const colorId = `bucket-color-${idx}`;
    const colorIn = el("input", {
      id: colorId,
      type: "color",
      value: b.color || "#1e663b",
      className: "bucket-color-input",
      "aria-label": `${b.name || "Bucket"} swatch color`,
    });
    const mobileTitle = el("strong", { className: "bucket-mobile-title", textContent: b.name || "(Unnamed)" });
    const buildMobileMeta = () => {
      const parts = [bucketTaxLabel(b.preferred_tax_bucket || "any")];
      if ((b.proxy_tickers || []).length) parts.push((b.proxy_tickers || []).slice(0, 3).join(", "));
      else if (b.is_flyer_sleeve) parts.push("Flyer cap");
      return parts.join(" · ");
    };
    const mobileMeta = el("span", { className: "muted bucket-mobile-meta", textContent: buildMobileMeta() });
    const mobileSwatchBar = el("span", {
      className: "bucket-mobile-swatch",
      style: { background: b.color || "#1e663b" },
      "aria-hidden": "true",
    });

    colorIn.addEventListener("input", () => {
      b.color = colorIn.value;
      mobileSwatchBar.style.background = colorIn.value;
      setSectionDirty("targets", true);
    });

    const nameIn = el("input", { type: "text", value: b.name || "", placeholder: "Bucket name" });
    nameIn.addEventListener("input", () => {
      b.name = nameIn.value;
      mobileTitle.textContent = b.name || "(Unnamed)";
      colorIn.setAttribute("aria-label", `${b.name || "Bucket"} swatch color`);
      setSectionDirty("targets", true);
      // Sync option label in other rows' parent selectors without losing focus
      wrap.querySelectorAll(`select[data-parent-sel] option[value="${CSS.escape(b.id)}"]`).forEach((opt) => {
        opt.textContent = b.name || "(Unnamed)";
      });
    });

    const hasChildren = state.bucketsDraft.some((other) => other.parent_id === b.id);
    const parentSel = el("select", { dataset: { parentSel: "1" } }, el("option", { value: "", textContent: "(Top-level)" }));
    if (!hasChildren) {
      state.bucketsDraft.forEach((cand) => {
        if (cand !== b && cand.id && !cand.parent_id) {
          parentSel.append(el("option", { value: cand.id, textContent: cand.name || "(Unnamed)" }));
        }
      });
    }
    parentSel.value = b.parent_id || "";
    parentSel.disabled = hasChildren;
    parentSel.title = hasChildren ? "Remove child buckets before nesting this parent" : "Optional parent bucket";
    parentSel.addEventListener("change", () => {
      b.parent_id = parentSel.value || null;
      setSectionDirty("targets", true);
      renderTargetsEditor();
    });

    const pctIn = el("input", {
      type: "number",
      step: "0.5",
      min: "0",
      max: "100",
      value: b.target_pct ?? 0,
      className: "num bucket-pct-input",
      "aria-label": `${b.name || "Bucket"} target percentage`,
    });
    pctIn.addEventListener("input", () => {
      b.target_pct = parseFloat(pctIn.value) || 0;
      setSectionDirty("targets", true);
      updateTargetsSumPill();
    });

    const taxSel = el(
      "select",
      {},
      el("option", { value: "any", textContent: "Any" }),
      el("option", { value: "taxable", textContent: "Taxable" }),
      el("option", { value: "tax_deferred", textContent: "Tax-Deferred" }),
      el("option", { value: "tax_free", textContent: "Tax-Free" }),
    );
    taxSel.value = b.preferred_tax_bucket || "any";
    taxSel.addEventListener("change", () => {
      b.preferred_tax_bucket = taxSel.value;
      mobileMeta.textContent = buildMobileMeta();
      setSectionDirty("targets", true);
    });

    const proxyIn = el("input", { type: "text", value: (b.proxy_tickers || []).join(", "), placeholder: "VTI, FSKAX" });
    proxyIn.addEventListener("input", () => {
      b.proxy_tickers = proxyIn.value.split(",").map((s) => s.trim().toUpperCase()).filter(Boolean);
      mobileMeta.textContent = buildMobileMeta();
      setSectionDirty("targets", true);
    });

    const flyerChk = el("input", {
      type: "checkbox",
      role: "switch",
      checked: Boolean(b.is_flyer_sleeve),
    });
    flyerChk.addEventListener("change", () => {
      b.is_flyer_sleeve = flyerChk.checked;
      mobileMeta.textContent = buildMobileMeta();
      setSectionDirty("targets", true);
    });

    const moveRow = (delta) => {
      const targetIdx = idx + delta;
      if (targetIdx < 0 || targetIdx >= state.bucketsDraft.length) return;
      const [item] = state.bucketsDraft.splice(idx, 1);
      state.bucketsDraft.splice(targetIdx, 0, item);
      setSectionDirty("targets", true);
      renderTargetsEditor();
    };

    const detailsId = `bucket-details-${idx}`;
    const expandBtn = el(
      "button",
      {
        type: "button",
        className: "btn btn-ghost btn-sm bucket-expand-btn",
        "aria-expanded": isExpanded ? "true" : "false",
        "aria-controls": detailsId,
        "aria-label": `${isExpanded ? "Collapse" : "Expand"} ${b.name || "bucket"} settings`,
      },
      tbIcon("chevron-down"),
    );

    const rowCard = el(
      "div",
      { className: `bucket-editor-row${b.parent_id ? " is-child" : ""}${isExpanded ? " is-expanded" : ""}` },
      el(
        "div",
        { className: "bucket-editor-top" },
        el(
          "div",
          { className: "field bucket-field-color" },
          el("label", { for: colorId, textContent: "Color" }),
          colorIn,
        ),
        el(
          "div",
          { className: "bucket-mobile-summary" },
          mobileSwatchBar,
          el("div", { className: "bucket-mobile-summary-text" }, mobileTitle, mobileMeta),
        ),
        el("div", { className: "field bucket-field-pct" }, el("label", { textContent: "Target %" }), pctIn),
        expandBtn,
      ),
      el(
        "div",
        { id: detailsId, className: "bucket-editor-details" },
        el("div", { className: "field bucket-field-name" }, el("label", { textContent: "Bucket Name" }), nameIn),
        el("div", { className: "field bucket-field-parent" }, el("label", { textContent: "Parent" }), parentSel),
        el("div", { className: "field bucket-field-tax" }, el("label", { textContent: "Preferred Tax" }), taxSel),
        el("div", { className: "field bucket-field-proxies" }, el("label", { textContent: "Proxy Tickers" }), proxyIn),
        el(
          "label",
          { className: "row-inline tb-switch-inline bucket-flyer-toggle" },
          el("span", { textContent: "Speculative Flyer Sleeve" }),
          flyerChk,
        ),
        el(
          "div",
          { className: "bucket-row-actions" },
          el(
            "div",
            { className: "bucket-move-group" },
            el(
              "button",
              {
                type: "button",
                className: "btn btn-ghost btn-sm bucket-move-btn",
                disabled: idx === 0,
                "aria-label": `Move ${b.name} up`,
                onClick: () => moveRow(-1),
              },
              makeUiIcon("arrow-up"),
            ),
            el(
              "button",
              {
                type: "button",
                className: "btn btn-ghost btn-sm bucket-move-btn",
                disabled: idx === state.bucketsDraft.length - 1,
                "aria-label": `Move ${b.name} down`,
                onClick: () => moveRow(1),
              },
              makeUiIcon("arrow-down"),
            ),
          ),
          el(
            "button",
            {
              type: "button",
              className: "btn btn-danger-ghost btn-sm bucket-remove-btn",
              "aria-label": `Remove ${b.name}`,
              onClick: () => {
                const removedId = b.id;
                _expandedBucketIds.delete(removedId);
                state.bucketsDraft.splice(idx, 1);
                state.bucketsDraft.forEach((other) => {
                  if (other.parent_id === removedId) other.parent_id = null;
                });
                setSectionDirty("targets", true);
                renderTargetsEditor();
              },
            },
            tbIcon("trash"),
            el("span", { className: "bucket-remove-label", textContent: "Remove" }),
          ),
        ),
      ),
    );

    expandBtn.addEventListener("click", () => {
      const next = !rowCard.classList.contains("is-expanded");
      rowCard.classList.toggle("is-expanded", next);
      expandBtn.setAttribute("aria-expanded", next ? "true" : "false");
      expandBtn.setAttribute("aria-label", `${next ? "Collapse" : "Expand"} ${b.name || "bucket"} settings`);
      if (next) _expandedBucketIds.add(b.id);
      else _expandedBucketIds.delete(b.id);
    });

    list.append(rowCard);
  });

  wrap.append(list);
  updateTargetsSumPill();
}

export function populatePolicyForm() {
  const p = state.overview?.policy;
  if (!p) return;
  $("pol-drift-abs").value = p.drift_abs_threshold_pct;
  $("pol-drift-rel").value = p.drift_rel_threshold_pct;
  $("pol-max-flyer").value = p.max_flyer_sleeve_pct;
  $("pol-max-single").value = p.max_single_stock_pct;
  $("pol-max-sector").value = p.max_sector_pct;
  $("pol-ltcg").value = p.default_ltcg_rate_pct;
  $("pol-stcg").value = p.default_stcg_rate_pct;
  $("pol-min-trade").value = p.min_trade_usd;
  $("pol-cadence").value = p.review_cadence;
  $("pol-legacy-mode").value = p.legacy_handling_mode || "carve_out";
  $("pol-whatif-basis").value = p.whatif_basis || "core";
  $("pol-ips").value = p.ips_notes || "";
  $("ctx-age").value = p.current_age != null ? String(p.current_age) : "";
  $("ctx-spending").value = p.annual_spending_usd != null ? String(p.annual_spending_usd) : "";
  $("ctx-income").value = p.other_annual_income_usd ? String(p.other_annual_income_usd) : "";

  const suiteBar = $("pol-suite-rates-bar");
  const suiteText = $("pol-suite-rates-text");
  const suiteBtn = $("apply-suite-rates-btn");
  if (suiteBar && suiteText && suiteBtn) {
    const fin = state.overview?.suite_finance_defaults || {};
    const hasSuiteRates = fin.ltcg_rate_pct != null || fin.stcg_rate_pct != null;
    if (!hasSuiteRates) {
      suiteBar.hidden = true;
    } else {
      const parts = [];
      if (fin.ltcg_rate_pct != null) parts.push(`LTCG ${fin.ltcg_rate_pct}%`);
      if (fin.stcg_rate_pct != null) parts.push(`STCG ${fin.stcg_rate_pct}%`);
      const synced = p.tax_rates_source === "suite";
      suiteText.textContent = synced
        ? `Using Suite tax defaults (${parts.join(" · ")}).`
        : `Suite tax defaults available (${parts.join(" · ")}).`;
      suiteBtn.hidden = synced;
      suiteBar.hidden = false;
    }
  }
}

function updateOutsideEquityPill() {
  const pill = $("outside-equity-pill");
  if (!pill) return;
  const netEq = (state.outsideAssetsDraft || []).reduce(
    (acc, a) => acc + Math.max(0, Number(a.estimated_value_usd || 0) - Number(a.debt_usd || 0)),
    0,
  );
  pill.textContent = `Outside Equity: ${fmtUsd(netEq)}`;
}

export function renderOutsideAssetsEditor() {
  const wrap = $("outside-assets-wrap");
  if (!wrap) return;
  wrap.replaceChildren();
  updateOutsideEquityPill();

  if (!state.outsideAssetsDraft.length) {
    wrap.append(
      el("p", {
        className: "muted",
        style: { fontSize: "0.84rem" },
        textContent: "No outside assets added yet.",
      }),
    );
    return;
  }

  const list = el("div", { className: "outside-asset-list", role: "region", "aria-label": "Outside real estate and illiquid assets" });
  state.outsideAssetsDraft.forEach((a, idx) => {
    const nameIn = el("input", { type: "text", value: a.name || "", placeholder: "e.g. Primary Home, Condo" });
    nameIn.addEventListener("input", () => {
      a.name = nameIn.value;
      setSectionDirty("context", true);
    });

    const catSel = el(
      "select",
      {},
      el("option", { value: "primary_residence", textContent: "Primary Residence" }),
      el("option", { value: "secondary_residence", textContent: "Second Home / Condo" }),
      el("option", { value: "investment_real_estate", textContent: "Investment Real Estate" }),
      el("option", { value: "private_equity", textContent: "Private Equity / Business" }),
      el("option", { value: "other", textContent: "Other Illiquid Asset" }),
    );
    catSel.value = a.category || "primary_residence";
    catSel.addEventListener("change", () => {
      a.category = catSel.value;
      setSectionDirty("context", true);
    });

    const valIn = el("input", { type: "number", step: "10000", min: "0", value: a.estimated_value_usd ?? "", placeholder: "Est. Value" });
    valIn.addEventListener("input", () => {
      a.estimated_value_usd = parseFloat(valIn.value) || 0;
      setSectionDirty("context", true);
      updateOutsideEquityPill();
    });

    const debtIn = el("input", { type: "number", step: "5000", min: "0", value: a.debt_usd ?? 0, placeholder: "0" });
    debtIn.addEventListener("input", () => {
      a.debt_usd = parseFloat(debtIn.value) || 0;
      setSectionDirty("context", true);
      updateOutsideEquityPill();
    });

    const cfIn = el("input", {
      type: "number",
      step: "1000",
      value: a.annual_cashflow_usd ?? "",
      placeholder: "-tax/HOA or +rent",
    });
    cfIn.addEventListener("input", () => {
      a.annual_cashflow_usd = cfIn.value === "" ? null : parseFloat(cfIn.value);
      setSectionDirty("context", true);
    });

    const noteIn = el("input", { type: "text", value: a.notes || "", placeholder: "Paid off, HOA/tax note..." });
    noteIn.addEventListener("input", () => {
      a.notes = noteIn.value;
      setSectionDirty("context", true);
    });

    list.append(
      el(
        "div",
        { className: "outside-asset-row" },
        el(
          "div",
          { className: "outside-asset-top" },
          el("div", { className: "field" }, el("label", { textContent: "Asset" }), nameIn),
          el("div", { className: "field" }, el("label", { textContent: "Category" }), catSel),
          el(
            "button",
            {
              type: "button",
              className: "btn-icon btn-icon-danger outside-asset-del",
              "aria-label": `Remove ${a.name || "asset"}`,
              onClick: () => {
                state.outsideAssetsDraft.splice(idx, 1);
                setSectionDirty("context", true);
                renderOutsideAssetsEditor();
              },
            },
            makeUiIcon("close"),
          ),
        ),
        el(
          "div",
          { className: "outside-asset-bottom" },
          el("div", { className: "field" }, el("label", { textContent: "Est. Value ($)" }), valIn),
          el("div", { className: "field" }, el("label", { textContent: "Debt ($)" }), debtIn),
          el("div", { className: "field" }, el("label", { textContent: "Annual Cashflow ($)" }), cfIn),
          el("div", { className: "field outside-field-notes" }, el("label", { textContent: "Notes" }), noteIn),
        ),
      ),
    );
  });

  wrap.append(list);
}
