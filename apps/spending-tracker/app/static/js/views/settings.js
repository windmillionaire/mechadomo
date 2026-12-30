import { preserveViewportState, tbIcon } from "toolbox-ui";
import { fmtUsd } from "../../charts.js";
import { api, downloadExport } from "../api.js";
import { $, confirmAction, formatBadgeLabel, scopeLabel, showToast } from "../dom.js";
import { actions, state } from "../state.js";

// ── Tab 3/4: Accounts, Imports, Categories, Rules, Portfolio Bridge & Settings

export function renderSettingsTab() {
  // Hide individual quick-add presets once that account already exists
  const existingNames = new Set(state.accounts.map((a) => a.name.trim().toLowerCase()));
  const presetNames = {
    chase_personal_checking: "chase personal checking",
    chase_cc: "chase credit card",
    chase_llc_checking: "chase llc checking",
    schwab_checking: "schwab checking",
  };
  let anyPresetVisible = false;
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-preset]")).forEach((btn) => {
    const nm = presetNames[btn.dataset.preset] || "";
    const exists = existingNames.has(nm);
    btn.hidden = exists;
    if (!exists) anyPresetVisible = true;
  });
  $("quick-presets-bar").hidden = !anyPresetVisible;

  const impSel = $("import-account-select");
  const prevVal = impSel.value;
  impSel.replaceChildren();
  if (!state.accounts.length) {
    impSel.append(new Option("Add an account first...", ""));
  } else {
    for (const a of state.accounts) {
      impSel.append(new Option(`${a.name} (${scopeLabel(a.entity_scope)} · ${a.account_type})`, a.id));
    }
    if (prevVal && state.accounts.some((a) => a.id === prevVal)) impSel.value = prevVal;
  }

  // Accounts list
  const accList = $("accounts-list");
  accList.replaceChildren();
  if (!state.accounts.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No accounts yet. Use the quick-add presets above or click + Add Account.";
    accList.append(p);
  } else {
    for (const a of state.accounts) {
      const item = document.createElement("div");
      item.className = "list-item";
      const left = document.createElement("div");
      left.className = "list-item-main";
      const top = document.createElement("div");
      top.className = "list-item-top";
      const nm = document.createElement("strong");
      nm.className = "list-item-title";
      nm.textContent = a.name;
      nm.title = a.name;
      const pill = document.createElement("span");
      pill.className = `pill ${a.entity_scope === "llc" ? "pill-llc" : ""}`;
      pill.textContent = scopeLabel(a.entity_scope);
      top.append(nm, pill);
      const sub = document.createElement("div");
      sub.className = "muted list-item-sub";
      sub.textContent = `${a.institution} · ${a.account_type.replace("_", " ")} · ${a.tx_count || 0} txs` +
        (a.last_tx_date ? ` (${a.first_tx_date} to ${a.last_tx_date})` : "");
      left.append(top, sub);

      const actBtns = document.createElement("div");
      actBtns.className = "list-item-actions";
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => actions.openAccountDialog(a));

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-ghost btn-sm text-danger";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async () => {
        const ok = await confirmAction({
          title: `Delete "${a.name}"?`,
          body: `This permanently removes "${a.name}" and all ${a.tx_count || 0} of its transactions.`,
          confirmLabel: "Delete Account",
          danger: true,
        });
        if (!ok) return;
        try {
          await api(`/api/accounts/${a.id}`, { method: "DELETE" });
          showToast(`Deleted account "${a.name}".`, { tone: "warm" });
          await actions.refreshAll();
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });
      actBtns.append(editBtn, delBtn);
      item.append(left, actBtns);
      accList.append(item);
    }
  }

  // Imports list
  const impList = $("imports-list");
  impList.replaceChildren();
  if (!state.imports.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No CSV imports yet.";
    impList.append(p);
  } else {
    for (const imp of state.imports.slice(0, 12)) {
      const item = document.createElement("div");
      item.className = "list-item";
      const left = document.createElement("div");
      left.className = "list-item-main";
      const nm = document.createElement("strong");
      nm.className = "list-item-title";
      nm.textContent = imp.filename;
      nm.title = imp.filename;
      const sub = document.createElement("div");
      sub.className = "muted list-item-sub";
      sub.textContent = `${imp.account_name} · +${imp.rows_inserted} new, ${imp.rows_duplicate} dupes · ${imp.date_min || "—"} to ${imp.date_max || "—"}`;
      left.append(nm, sub);

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-ghost btn-sm text-danger";
      delBtn.textContent = "Undo";
      delBtn.addEventListener("click", async () => {
        const ok = await confirmAction({
          title: "Undo CSV import?",
          body: `Remove "${imp.filename}" and its ${imp.rows_inserted} imported transaction(s)?`,
          confirmLabel: "Undo Import",
          danger: true,
        });
        if (!ok) return;
        try {
          await api(`/api/imports/${imp.id}`, { method: "DELETE" });
          showToast(`Undid import "${imp.filename}".`, { tone: "warm" });
          await actions.refreshAll();
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });
      item.append(left, delBtn);
      impList.append(item);
    }
  }

  // Categories grid
  const catList = $("categories-manager-list");
  catList.replaceChildren();
  for (const c of state.categories) {
    const item = document.createElement("div");
    item.className = "cat-chip-item";
    const left = document.createElement("div");
    left.className = "cat-chip-left";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = c.color || "#64748b";
    const nm = document.createElement("span");
    nm.className = "cat-chip-name";
    nm.textContent = c.name;
    nm.title = c.name;
    const sc = document.createElement("span");
    sc.className = `pill cat-chip-scope ${c.entity_scope === "llc" ? "pill-llc" : ""}`;
    sc.textContent = scopeLabel(c.entity_scope);
    left.append(sw, nm, sc);

    const catActs = document.createElement("div");
    catActs.className = "cat-chip-actions";

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm cat-chip-edit-btn";
    editBtn.textContent = "Edit";
    editBtn.title = `Edit category "${c.name}"`;
    editBtn.addEventListener("click", () => actions.openCategoryDialog(c));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger cat-chip-del-btn";
    delBtn.title = `Delete category "${c.name}"`;
    delBtn.setAttribute("aria-label", `Delete category ${c.name}`);
    delBtn.append(tbIcon("close"));
    delBtn.addEventListener("click", () => actions.openDeleteCategoryDialog(c));
    catActs.append(editBtn, delBtn);
    item.append(left, catActs);
    catList.append(item);
  }

  // Rules table (searchable, sortable, paginated)
  renderRulesManager();

  // Settings form
  const st = state.overview?.settings || {};
  $("llc-label-input").value = st.llc_label || "LLC";
  $("opaque-threshold-input").value = String(st.opaque_threshold_usd ?? 250);
  $("life-notes-input").value = st.life_notes || "";
}

export function syncRuleSortHeaders() {
  const table = $("rules-table");
  if (!table) return;
  table.querySelectorAll("thead th .sort-btn").forEach((btn) => {
    const col = btn.dataset.ruleSort;
    const th = btn.closest("th");
    const active = col === state.rulesUi.sortBy;
    btn.classList.toggle("is-sorted", active);
    btn.classList.toggle("is-sorted-asc", active && state.rulesUi.sortDir === "asc");
    if (th) {
      th.setAttribute("aria-sort", active ? (state.rulesUi.sortDir === "asc" ? "ascending" : "descending") : "none");
    }
    btn.querySelector("svg")?.remove();
    btn.append(tbIcon("chevron-down", "sm"));
  });
}

export function renderRulesManager() {
  preserveViewportState($("workspace-main"), () =>
    preserveViewportState($("rules-table-wrapper"), _renderRulesManagerBody),
  );
}

function _renderRulesManagerBody() {
  syncRuleSortHeaders();

  const ui = state.rulesUi;
  const allRules = state.rules || [];
  $("rules-count-pill").textContent = `${allRules.length.toLocaleString()} Rule${allRules.length === 1 ? "" : "s"}`;

  // Sync category filter dropdown without clobbering current selection
  const catSel = $("rules-category-filter");
  const curCat = ui.category;
  catSel.replaceChildren(
    new Option("All Categories", ""),
    new Option("Flow-only (Transfer / Tax / Income)", "__flow_only__"),
  );
  for (const c of state.categories) {
    catSel.append(new Option(`${c.name} (${scopeLabel(c.entity_scope)})`, c.id));
  }
  catSel.value = curCat;

  const hasFilters = Boolean(ui.search.trim() || ui.scope || ui.category || ui.source);
  $("rules-reset-btn").hidden = !hasFilters;

  // Filter
  const q = ui.search.trim().toLowerCase();
  const filtered = allRules.filter((r) => {
    if (ui.scope && (r.account_scope || "any") !== ui.scope) return false;
    if (ui.source && (r.source || "") !== ui.source) return false;
    if (ui.category === "__flow_only__") {
      if (r.category_id) return false;
    } else if (ui.category && r.category_id !== ui.category) {
      return false;
    }
    if (q) {
      const hay = `${r.pattern || ""} ${r.clean_merchant || ""} ${r.category_name || ""} ${r.flow_kind || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  // Sort
  const dirMul = ui.sortDir === "desc" ? -1 : 1;
  const getTargetLabel = (r) => (r.category_name || r.flow_kind || "Rule").toLowerCase();
  filtered.sort((a, b) => {
    let va = "";
    let vb = "";
    if (ui.sortBy === "category") {
      va = getTargetLabel(a);
      vb = getTargetLabel(b);
    } else if (ui.sortBy === "scope") {
      va = (a.account_scope || "any").toLowerCase();
      vb = (b.account_scope || "any").toLowerCase();
    } else if (ui.sortBy === "source") {
      va = (a.source || "").toLowerCase();
      vb = (b.source || "").toLowerCase();
    } else if (ui.sortBy === "created_at") {
      va = a.created_at || "";
      vb = b.created_at || "";
    } else {
      va = (a.pattern || "").toLowerCase();
      vb = (b.pattern || "").toLowerCase();
    }
    if (va < vb) return -1 * dirMul;
    if (va > vb) return 1 * dirMul;
    return (a.pattern || "").localeCompare(b.pattern || "");
  });

  const emptyEl = $("rules-empty-msg");
  const wrapEl = $("rules-table-wrapper");
  const pagerEl = $("rules-pagination");
  const tbody = $("rules-tbody");
  tbody.replaceChildren();

  if (!allRules.length) {
    emptyEl.textContent = "No custom merchant rules yet. Rules are created automatically when you run AI Categorize or click '+ Add Rule'.";
    emptyEl.hidden = false;
    wrapEl.hidden = true;
    pagerEl.hidden = true;
    return;
  }

  if (!filtered.length) {
    emptyEl.textContent = "No rules match your current search or filters.";
    emptyEl.hidden = false;
    wrapEl.hidden = true;
    pagerEl.hidden = true;
    return;
  }

  emptyEl.hidden = true;
  wrapEl.hidden = false;

  // Paginate (cursor window)
  const pageSize = Math.max(10, Number(ui.pageSize) || 25);
  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  if (ui.page > totalPages) ui.page = totalPages;
  if (ui.page < 1) ui.page = 1;
  const startIdx = (ui.page - 1) * pageSize;
  const endIdx = Math.min(filtered.length, startIdx + pageSize);
  const slice = filtered.slice(startIdx, endIdx);

  for (const r of slice) {
    const tr = document.createElement("tr");

    // Pattern & clean name
    const tdPat = document.createElement("td");
    tdPat.dataset.label = "Pattern";
    const pCell = document.createElement("div");
    pCell.className = "rule-pat-cell";
    const code = document.createElement("code");
    code.textContent = r.pattern;
    pCell.append(code);
    if (r.clean_merchant && r.clean_merchant.toLowerCase() !== (r.pattern || "").toLowerCase()) {
      const cl = document.createElement("span");
      cl.className = "rule-clean-name";
      cl.textContent = r.clean_merchant;
      pCell.append(cl);
    }
    tdPat.append(pCell);

    // Maps To
    const tdMap = document.createElement("td");
    tdMap.dataset.label = "Maps To";
    const mCell = document.createElement("div");
    mCell.className = "rule-map-cell";
    const pill = document.createElement("span");
    pill.className = "pill";
    if (r.category_color) {
      const dot = document.createElement("span");
      dot.className = "badge-dot";
      dot.style.background = r.category_color;
      pill.append(dot);
    }
    const pillLabel = document.createElement("span");
    pillLabel.textContent = r.category_name || formatBadgeLabel(r.flow_kind) || "Rule";
    pill.append(pillLabel);
    mCell.append(tbIcon("arrow-right", "sm"), pill);
    tdMap.append(mCell);

    // Scope
    const tdScope = document.createElement("td");
    tdScope.dataset.label = "Scope";
    const scPill = document.createElement("span");
    const scVal = r.account_scope || "any";
    scPill.className = `pill ${scVal === "llc" ? "pill-llc" : ""}`;
    scPill.textContent = scopeLabel(scVal);
    tdScope.append(scPill);

    // Source
    const tdSrc = document.createElement("td");
    tdSrc.dataset.label = "Source";
    tdSrc.className = "muted";
    tdSrc.style.fontSize = "0.78rem";
    tdSrc.textContent = r.source === "user" ? "Manual" : formatBadgeLabel(r.source || "ai");

    // Added date
    const tdDate = document.createElement("td");
    tdDate.dataset.label = "Added";
    tdDate.className = "num tx-date-td";
    tdDate.textContent = (r.created_at || "").slice(0, 10) || "—";

    // Actions
    const tdAct = document.createElement("td");
    tdAct.className = "col-act";
    tdAct.dataset.label = "Actions";
    const actWrap = document.createElement("div");
    actWrap.className = "tx-act-row";
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => actions.openRuleDialogFromRule(r));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger tx-del-btn";
    delBtn.title = `Delete rule "${r.pattern}"`;
    delBtn.setAttribute("aria-label", `Delete rule ${r.pattern}`);
    delBtn.append(tbIcon("close"));
    delBtn.addEventListener("click", async () => {
      const ruleSnapshot = {
        pattern: r.pattern,
        match_type: r.match_type || "contains",
        account_scope: r.account_scope || "any",
        clean_merchant: r.clean_merchant || "",
        category_id: r.category_id || null,
        flow_kind: r.flow_kind || "",
        entity_scope: r.entity_scope || "",
        is_one_off: r.is_one_off ?? null,
        priority: r.priority ?? 100,
        apply_to_existing: false,
      };
      try {
        await api(`/api/rules/${r.id}`, { method: "DELETE" });
        await actions.refreshAll();
        showToast(`Deleted rule "${r.pattern}".`, {
          tone: "warm",
          onUndo: async () => {
            await api("/api/rules", { method: "POST", body: ruleSnapshot });
            await actions.refreshAll();
            showToast(`Restored rule "${r.pattern}".`, { tone: "ok" });
          },
        });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });
    actWrap.append(editBtn, delBtn);
    tdAct.append(actWrap);

    tr.append(tdPat, tdMap, tdScope, tdSrc, tdDate, tdAct);
    tbody.append(tr);
  }

  // Update pagination bar
  pagerEl.hidden = false;
  const filterNote = filtered.length < allRules.length ? ` (filtered from ${allRules.length.toLocaleString()})` : "";
  $("rules-page-info").textContent = `Showing ${(startIdx + 1).toLocaleString()}–${endIdx.toLocaleString()} of ${filtered.length.toLocaleString()} rules${filterNote}`;
  $("rules-page-num").textContent = `${ui.page} / ${totalPages}`;
  $("rules-page-size").value = String(pageSize);

  const prevBtn = $("rules-prev-btn");
  const prevSpan = document.createElement("span");
  prevSpan.textContent = "Prev";
  prevBtn.replaceChildren(tbIcon("arrow-left", "sm"), prevSpan);
  prevBtn.disabled = ui.page <= 1;

  const nextBtn = $("rules-next-btn");
  const nextSpan = document.createElement("span");
  nextSpan.textContent = "Next";
  nextBtn.replaceChildren(nextSpan, tbIcon("arrow-right", "sm"));
  nextBtn.disabled = ui.page >= totalPages;
}

export function renderPortfolioBridge() {
  const card = $("portfolio-bridge-card");
  card.replaceChildren();

  const p = state.portfolio;
  if (!p || !p.configured) {
    const div = document.createElement("p");
    div.className = "muted";
    div.textContent = "Portfolio Planner bridge is not configured on this server.";
    card.append(div);
    actions.renderPortfolioRunwayStrip();
    return;
  }

  if (!p.found) {
    const div = document.createElement("p");
    div.className = "muted";
    div.textContent = p.reason || "No Portfolio Planner summary found for your email.";
    card.append(div);
    actions.renderPortfolioRunwayStrip();
    return;
  }

  const life = p.life_context || {};
  const box = document.createElement("div");
  box.className = "callout";
  const rows = [
    `Connected (as of ${p.as_of_date || "latest"})${p.is_sample_portfolio ? " · Sample Portfolio" : ""}`,
    `Investable Portfolio: ${fmtUsd(p.total_investable_usd)} (Core: ${fmtUsd(p.core_investable_usd)} · Legacy: ${fmtUsd(p.legacy_value_usd)})`,
    `Fixed-Income + Cash Sleeve: ${fmtUsd(p.fixed_income_and_cash_usd)}`,
    `Combined Net Worth (incl. outside equity): ${fmtUsd(life.combined_net_worth_usd)}`,
  ];
  for (const r of rows) {
    const line = document.createElement("div");
    line.className = "num";
    line.textContent = r;
    box.append(line);
  }
  card.append(box);
  actions.renderPortfolioRunwayStrip();
}

export function wireSettingsEvents() {
  $("settings-export-json-btn").addEventListener("click", () => downloadExport("json"));
  $("settings-export-csv-btn").addEventListener("click", () => downloadExport("csv"));

  $("reapply-rules-btn").addEventListener("click", async () => {
    const res = await api("/api/rules/reapply", { method: "POST" });
    showToast(`Re-applied rules to ${res.reapplied_count} unlocked transactions.`);
    await actions.refreshAll();
  });

  // Merchant Rules search, filters, sorting, and pagination
  $("rules-search").addEventListener("input", (e) => {
    state.rulesUi.search = e.target.value;
    state.rulesUi.page = 1;
    renderRulesManager();
  });
  $("rules-scope-filter").addEventListener("change", (e) => {
    state.rulesUi.scope = e.target.value;
    state.rulesUi.page = 1;
    renderRulesManager();
  });
  $("rules-category-filter").addEventListener("change", (e) => {
    state.rulesUi.category = e.target.value;
    state.rulesUi.page = 1;
    renderRulesManager();
  });
  $("rules-source-filter").addEventListener("change", (e) => {
    state.rulesUi.source = e.target.value;
    state.rulesUi.page = 1;
    renderRulesManager();
  });
  $("rules-reset-btn").addEventListener("click", () => {
    state.rulesUi.search = "";
    state.rulesUi.scope = "";
    state.rulesUi.category = "";
    state.rulesUi.source = "";
    state.rulesUi.page = 1;
    $("rules-search").value = "";
    $("rules-scope-filter").value = "";
    $("rules-category-filter").value = "";
    $("rules-source-filter").value = "";
    renderRulesManager();
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#rules-table thead .sort-btn")).forEach((btn) => {
    btn.addEventListener("click", () => {
      const col = btn.dataset.ruleSort;
      if (!col) return;
      if (state.rulesUi.sortBy === col) {
        state.rulesUi.sortDir = state.rulesUi.sortDir === "asc" ? "desc" : "asc";
      } else {
        state.rulesUi.sortBy = col;
        state.rulesUi.sortDir = col === "created_at" ? "desc" : "asc";
      }
      state.rulesUi.page = 1;
      renderRulesManager();
    });
  });
  $("rules-page-size").addEventListener("change", (e) => {
    state.rulesUi.pageSize = Number(e.target.value) || 25;
    state.rulesUi.page = 1;
    renderRulesManager();
  });
  $("rules-prev-btn").addEventListener("click", () => {
    if (state.rulesUi.page > 1) {
      state.rulesUi.page -= 1;
      renderRulesManager();
      $("rules-table-wrapper").scrollTop = 0;
    }
  });
  $("rules-next-btn").addEventListener("click", () => {
    state.rulesUi.page += 1;
    renderRulesManager();
    $("rules-table-wrapper").scrollTop = 0;
  });

  // Settings & Portfolio refresh
  $("refresh-portfolio-btn").addEventListener("click", async () => {
    await actions.refreshPortfolioContext();
    showToast("Portfolio context refreshed.");
  });
  $("settings-form").addEventListener("input", () => {
    $("settings-save-status").textContent = "";
  });
  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/settings", {
        method: "PATCH",
        body: {
          llc_label: $("llc-label-input").value,
          opaque_threshold_usd: Number($("opaque-threshold-input").value || 250),
          life_notes: $("life-notes-input").value,
        },
      });
      $("settings-save-status").textContent = "Saved";
      showToast("Settings saved.");
      await actions.refreshAll();
    } catch (err) {
      showToast(err.message);
    }
  });

  // Demo seed & Clear
  const seedDemo = async () => {
    try {
      await api("/api/demo/seed", { method: "POST" });
      showToast("Loaded 6-month Personal + LLC sample workspace.");
      await actions.refreshAll();
    } catch (err) {
      showToast(err.message);
    }
  };
  $("seed-demo-btn").addEventListener("click", seedDemo);
  $("settings-seed-demo-btn").addEventListener("click", seedDemo);
  $("clear-sample-btn").addEventListener("click", async () => {
    await api("/api/data/clear", { method: "POST", body: { scope: "sample" } });
    showToast("Sample data cleared.");
    await actions.refreshAll();
  });
  $("clear-all-data-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Clear ALL workspace data?",
      body: "This permanently deletes ALL accounts, transactions, imports, and custom merchant rules in your workspace.",
      confirmLabel: "Clear Everything",
      danger: true,
    });
    if (!ok) return;
    await api("/api/data/clear", { method: "POST", body: { scope: "all" } });
    showToast("All workspace data cleared.", { tone: "warm" });
    await actions.refreshAll();
  });
}
