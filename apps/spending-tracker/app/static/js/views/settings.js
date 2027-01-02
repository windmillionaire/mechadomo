import { closeActionMenu, createCardActions, createOverflowButton, preserveViewportState, scrollIntoViewSafe, tbIcon } from "toolbox-ui";
import { api } from "../api.js";
import { $, confirmAction, formatBadgeLabel, formatMonthLabel, llcLabel, scopeLabel, showToast } from "../dom.js";
import { actions, state } from "../state.js";

// ── Tab 3/4: Accounts, Statement Coverage, Imports, Categories, Rules ─────────

const SHORT_MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function formatShortMonth(ym) {
  if (!ym || ym.length < 7) return ym || "";
  const m = Number(ym.slice(5, 7));
  if (m >= 1 && m <= 12) return SHORT_MONTH_NAMES[m - 1];
  return ym;
}

async function archiveOrRestoreAccount(acc, nextArchived) {
  const id = acc.account_id || acc.id;
  const name = acc.name || "Account";
  try {
    await api(`/api/accounts/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: { archived: Boolean(nextArchived) },
    });
    await actions.refreshAll();
    showToast(
      nextArchived ? `Archived "${name}".` : `Restored "${name}".`,
      {
        tone: "ok",
        onUndo: async () => {
          await api(`/api/accounts/${encodeURIComponent(id)}`, {
            method: "PATCH",
            body: { archived: !nextArchived },
          });
          await actions.refreshAll();
          showToast(nextArchived ? `Restored "${name}".` : `Archived "${name}".`);
        },
      },
    );
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

async function deleteAccountWithConfirm(acc) {
  const id = acc.account_id || acc.id;
  const name = acc.name || "Account";
  const txCount = Number(acc.tx_count || 0);
  const ok = await confirmAction({
    title: `Delete "${name}"?`,
    body: `This permanently removes "${name}" and all ${txCount} of its transactions.`,
    confirmLabel: "Delete Account",
    danger: true,
  });
  if (!ok) return;
  try {
    await api(`/api/accounts/${encodeURIComponent(id)}`, { method: "DELETE" });
    showToast(`Deleted account "${name}".`, { tone: "warm" });
    await actions.refreshAll();
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

export function renderStatementCoverage() {
  closeActionMenu();
  const card = $("statement-coverage-card");
  const list = $("statement-coverage-list");
  if (!card || !list) return;

  const cov = state.overview?.statement_coverage;
  const covAccounts = Array.isArray(cov?.accounts) ? cov.accounts : [];
  const acctById = new Map((state.accounts || []).map((a) => [a.id, a]));
  const archived = state.archivedAccounts || [];
  const lbl = llcLabel();

  card.hidden = false;
  const pill = $("coverage-summary-pill");
  const legend = $("coverage-legend");
  const sub = $("coverage-subtitle");

  if (!cov || !covAccounts.length) {
    if (pill) pill.hidden = true;
    if (legend) legend.hidden = true;
    if (sub) {
      sub.textContent = `Trailing 6-month CSV coverage and default Personal vs. ${lbl} scope`;
    }
    list.replaceChildren();
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = archived.length
      ? "No active accounts. Restore an archived account below or add a new one."
      : "No accounts added yet. Add a bank or card to import CSVs.";
    list.append(p);
    return;
  }

  if (pill) {
    pill.hidden = false;
    if (cov.gap_count === 0) {
      pill.className = "pill pill-ok num";
      pill.textContent = `All ${cov.active_count} current`;
    } else {
      pill.className = `pill ${cov.stale_count > 0 ? "pill-danger" : "pill-warm"} num`;
      pill.textContent = `${cov.gap_count} of ${cov.active_count} need CSV`;
    }
  }
  if (legend) legend.hidden = false;

  if (sub) {
    const archPart = cov.archived_count > 0 ? ` · ${cov.archived_count} archived` : "";
    sub.textContent = `Trailing 6-month CSV coverage and default Personal vs. ${lbl} scope${archPart}`;
  }

  list.replaceChildren();
  for (const acc of covAccounts) {
    const fullAcc = acctById.get(acc.account_id) || {
      id: acc.account_id,
      name: acc.name,
      institution: acc.institution,
      account_mask: acc.account_mask,
      account_type: acc.account_type,
      entity_scope: acc.entity_scope,
      notes: acc.notes,
      tx_count: acc.tx_count,
      archived: false,
    };

    const row = document.createElement("div");
    row.className = `cov-row cov-status-${acc.status}`;
    row.dataset.accountId = acc.account_id;

    const info = document.createElement("div");
    info.className = "cov-info";

    const head = document.createElement("div");
    head.className = "cov-head";
    const nm = document.createElement("strong");
    nm.className = "cov-name";
    nm.textContent = acc.account_mask ? `${acc.name} ${acc.account_mask}` : acc.name;
    nm.title = acc.name;

    const scPill = document.createElement("span");
    scPill.className = `pill ${acc.entity_scope === "llc" ? "pill-llc" : ""}`;
    scPill.textContent = scopeLabel(acc.entity_scope);

    const stPill = document.createElement("span");
    if (acc.status === "ok") {
      stPill.className = "pill pill-ok num";
      stPill.textContent = "Current";
    } else if (acc.status === "empty") {
      stPill.className = "pill pill-warm";
      stPill.textContent = "No statements";
    } else {
      stPill.className = `pill ${acc.status === "stale" ? "pill-danger" : "pill-warm"} num`;
      const parts = [];
      if (acc.missing_months?.length) {
        parts.push(`${acc.missing_months.length} mo gap`);
      }
      if (acc.gap_days !== null && acc.gap_days !== undefined && acc.gap_days > 35) {
        parts.push(`${acc.gap_days}d old`);
      } else if (acc.peer_gap_days !== null && acc.peer_gap_days !== undefined && acc.peer_gap_days > 31) {
        parts.push(`${acc.peer_gap_days}d behind`);
      }
      stPill.textContent = parts.join(" · ") || "Needs update";
    }
    head.append(nm, scPill, stPill);

    const meta = document.createElement("div");
    meta.className = "cov-meta muted num";
    const metaBits = [
      acc.institution,
      String(acc.account_type || "checking").replace("_", " "),
      `${acc.tx_count || 0} txs`,
    ].filter(Boolean);
    if (acc.last_import_date_max) {
      metaBits.push(`CSV through ${acc.last_import_date_max}`);
    } else if (acc.last_tx_date) {
      metaBits.push(`Last tx ${acc.last_tx_date}`);
    } else {
      metaBits.push("No CSVs uploaded");
    }
    if (acc.missing_months?.length) {
      const missStr = acc.missing_months.map(formatShortMonth).join(", ");
      metaBits.push(`Missing ${missStr}`);
    }
    meta.textContent = metaBits.join(" · ");
    info.append(head, meta);

    if (acc.notes) {
      const note = document.createElement("div");
      note.className = "cov-note muted";
      note.textContent = acc.notes;
      info.append(note);
    }

    // 6-month visual strip
    const monthsWrap = document.createElement("div");
    monthsWrap.className = "cov-months-grid";
    monthsWrap.setAttribute("role", "list");
    monthsWrap.setAttribute("aria-label", `6-month statement coverage for ${acc.name}`);
    for (const cell of acc.months || []) {
      const box = document.createElement("div");
      box.className = `cov-month-cell is-${cell.state}`;
      box.setAttribute("role", "listitem");
      const mLong = formatMonthLabel(cell.month);
      const stateDesc = cell.state === "covered"
        ? (cell.tx_count > 0 ? `${cell.tx_count} tx` : "Covered by import")
        : cell.state === "missing"
          ? "Missing statement"
          : cell.state === "in_progress"
            ? "Current month in progress"
            : "Before first statement";
      box.title = `${mLong}: ${stateDesc}`;
      box.setAttribute("aria-label", `${mLong}: ${stateDesc}`);

      const bar = document.createElement("span");
      bar.className = "cov-month-bar";
      bar.setAttribute("aria-hidden", "true");
      const mLbl = document.createElement("span");
      mLbl.className = "cov-month-label";
      mLbl.textContent = formatShortMonth(cell.month);
      box.append(bar, mLbl);
      monthsWrap.append(box);
    }

    const rowBody = document.createElement("div");
    rowBody.className = "cov-row-body";
    rowBody.append(info, monthsWrap);

    /** @type {import("toolbox-ui").CardPrimaryAction[]} */
    const covPrimary = [
      {
        label: "Upload",
        icon: "upload",
        title: `Upload CSV statement for ${acc.name}`,
        onClick: () => {
          const impSel = $("import-account-select");
          if (impSel) impSel.value = acc.account_id;
          const dz = $("csv-dropzone");
          if (dz) scrollIntoViewSafe(dz, { behavior: "smooth", block: "center" });
          $("csv-file-input")?.click();
        },
      },
    ];

    /** @type {import("toolbox-ui").ActionMenuItem[]} */
    const accMenuItems = [
      {
        label: "Edit",
        icon: "edit",
        onSelect: () => actions.openAccountDialog(fullAcc),
      },
      {
        label: "Archive",
        icon: "archive",
        onSelect: () => archiveOrRestoreAccount(acc, true),
      },
      { divider: true },
      {
        label: "Delete",
        icon: "trash",
        tone: "danger",
        onSelect: () => deleteAccountWithConfirm(acc),
      },
    ];

    const rowActs = createCardActions({
      primary: covPrimary,
      overflow: accMenuItems,
      ariaLabel: `Actions for ${acc.name}`,
      moreLabel: `More actions for ${acc.name}`,
    });

    row.append(rowBody, rowActs);
    list.append(row);
  }
}

export function renderSettingsTab() {
  renderStatementCoverage();

  // Hide individual quick-add presets once that account already exists (active or archived)
  const existingNames = new Set(
    [...state.accounts, ...(state.archivedAccounts || [])].map((a) => a.name.trim().toLowerCase()),
  );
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

  // Archived accounts collapsible disclosure inside Accounts & Statement Coverage card
  const buildArchivedAccountItem = (a) => {
    const item = document.createElement("div");
    item.className = "list-item is-archived";
    const left = document.createElement("div");
    left.className = "list-item-main";
    const top = document.createElement("div");
    top.className = "list-item-top";
    const nm = document.createElement("strong");
    nm.className = "list-item-title";
    nm.textContent = a.account_mask ? `${a.name} ${a.account_mask}` : a.name;
    nm.title = a.name;
    const pill = document.createElement("span");
    pill.className = `pill ${a.entity_scope === "llc" ? "pill-llc" : ""}`;
    pill.textContent = scopeLabel(a.entity_scope);
    const archPill = document.createElement("span");
    archPill.className = "pill";
    archPill.textContent = "Archived";
    top.append(nm, pill, archPill);

    const sub = document.createElement("div");
    sub.className = "muted list-item-sub num";
    const spanText = a.last_tx_date ? ` (${a.first_tx_date} to ${a.last_tx_date})` : "";
    const impSuffix = a.last_import_date_max && a.last_import_date_max !== a.last_tx_date
      ? ` · CSV max ${a.last_import_date_max}`
      : "";
    sub.textContent = `${a.institution} · ${a.account_type.replace("_", " ")} · ${a.tx_count || 0} txs${spanText}${impSuffix}`;
    left.append(top, sub);

    if (a.notes) {
      const noteEl = document.createElement("div");
      noteEl.className = "muted list-item-note";
      noteEl.textContent = a.notes;
      left.append(noteEl);
    }

    /** @type {import("toolbox-ui").CardPrimaryAction[]} */
    const archPrimary = [
      {
        label: "Restore",
        icon: "undo",
        title: `Restore "${a.name}" to active accounts`,
        onClick: () => archiveOrRestoreAccount(a, false),
      },
      {
        label: "Edit",
        icon: "edit",
        title: `Edit "${a.name}"`,
        onClick: () => actions.openAccountDialog(a),
      },
      {
        icon: "trash",
        variant: "danger",
        ariaLabel: `Delete ${a.name}`,
        title: `Delete "${a.name}"`,
        onClick: () => deleteAccountWithConfirm(a),
      },
    ];

    const actBtns = createCardActions({
      primary: archPrimary,
      ariaLabel: `Actions for archived account ${a.name}`,
      className: "list-item-actions",
    });

    item.append(left, actBtns);
    return item;
  };

  const archDisc = $("archived-accounts-disclosure");
  const archList = $("archived-accounts-list");
  const archSummary = $("archived-accounts-summary");
  const archived = state.archivedAccounts || [];
  if (archDisc && archList) {
    archList.replaceChildren();
    archDisc.hidden = archived.length === 0;
    if (archSummary) {
      archSummary.textContent = `Archived Accounts (${archived.length})`;
    }
    for (const a of archived) {
      archList.append(buildArchivedAccountItem(a));
    }
  }

  // Recent Imports disclosure (collapsed by default inside Upload card)
  const impDisc = $("import-history-disclosure");
  const impCountEl = $("import-history-count");
  const impLatestEl = $("import-history-latest");
  const impList = $("imports-list");
  const imports = state.imports || [];
  if (impDisc) {
    impDisc.hidden = imports.length === 0;
  }
  if (impCountEl) {
    const sp = impCountEl.querySelector("span") || impCountEl;
    sp.textContent = String(imports.length);
  }
  if (impLatestEl) {
    if (imports.length > 0) {
      const latest = imports[0];
      const dateStr = (latest.created_at || "").slice(0, 10);
      impLatestEl.textContent = `Latest: ${latest.filename}${dateStr ? ` (${dateStr})` : ""}`;
    } else {
      impLatestEl.textContent = "";
    }
  }
  if (impList) {
    impList.replaceChildren();
    for (const imp of imports.slice(0, 12)) {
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
  closeActionMenu();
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
      const hay = `${r.pattern || ""} ${r.clean_merchant || ""} ${r.category_name || ""} ${r.flow_kind || ""} ${r.match_type || ""} ${r.entity_scope || ""}`.toLowerCase();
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
    emptyEl.textContent = "No merchant rules yet. Add one above or create rules via AI Categorize.";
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
    const patHead = document.createElement("div");
    patHead.className = "rule-pat-head";
    const code = document.createElement("code");
    code.textContent = r.pattern;
    patHead.append(code);
    if (r.match_type && r.match_type !== "contains") {
      const mtPill = document.createElement("span");
      mtPill.className = "pill pill-accent";
      mtPill.textContent = r.match_type === "regex" ? "Regex" : "Exact";
      patHead.append(mtPill);
    }
    const prio = Number(r.priority ?? 100);
    if (Number.isFinite(prio) && prio !== 100) {
      const prPill = document.createElement("span");
      prPill.className = "pill num";
      prPill.textContent = `P${prio}`;
      prPill.title = `Rule priority ${prio} (default 100)`;
      patHead.append(prPill);
    }
    pCell.append(patHead);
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
    if (r.entity_scope) {
      const forcePill = document.createElement("span");
      forcePill.className = `pill ${r.entity_scope === "llc" ? "pill-llc" : ""}`;
      forcePill.textContent = `Force ${scopeLabel(r.entity_scope)}`;
      mCell.append(forcePill);
    }
    if (r.is_one_off === true) {
      const ooPill = document.createElement("span");
      ooPill.className = "pill pill-warm";
      ooPill.textContent = "One-off";
      mCell.append(ooPill);
    } else if (r.is_one_off === false) {
      const blPill = document.createElement("span");
      blPill.className = "pill";
      blPill.textContent = "Baseline";
      mCell.append(blPill);
    }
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

    // Actions (compact overflow on desktop, flush .tb-card-actions footer on mobile stacked cards)
    const tdAct = document.createElement("td");
    tdAct.className = "col-act";
    tdAct.dataset.label = "Actions";

    const handleDeleteRule = async () => {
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
    };

    /** @type {import("toolbox-ui").ActionMenuItem[]} */
    const ruleMenuItems = [
      {
        label: "Edit",
        icon: "edit",
        onSelect: () => actions.openRuleDialogFromRule(r),
      },
      { divider: true },
      {
        label: "Delete",
        icon: "trash",
        tone: "danger",
        onSelect: handleDeleteRule,
      },
    ];

    /** @type {import("toolbox-ui").CardPrimaryAction[]} */
    const ruleCardPrimary = [
      {
        label: "Edit",
        icon: "edit",
        ariaLabel: `Edit rule ${r.pattern}`,
        onClick: () => actions.openRuleDialogFromRule(r),
      },
      {
        icon: "trash",
        variant: "danger",
        ariaLabel: `Delete rule ${r.pattern}`,
        title: `Delete rule "${r.pattern}"`,
        onClick: handleDeleteRule,
      },
    ];

    tdAct.append(
      createOverflowButton({
        items: ruleMenuItems,
        ariaLabel: `Actions for rule ${r.pattern}`,
        title: `Actions for rule ${r.pattern}`,
        className: "rules-row-more-desktop",
        align: "end",
      }),
      createCardActions({
        primary: ruleCardPrimary,
        ariaLabel: `Actions for rule ${r.pattern}`,
        className: "rules-row-actions-mobile",
      }),
    );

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
  actions.renderPortfolioRunwayStrip();
}

export function wireSettingsEvents() {
  $("reapply-rules-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/rules/reapply", { method: "POST" });
      const reapplied = Number(res.reapplied_count || 0);
      const pairsNew = Number(res.transfers?.pairs_newly_matched || 0);
      const totalPairs = Number(res.transfers?.total_pairs_found || 0);
      const parts = [];
      if (reapplied > 0) parts.push(`re-applied rules to ${reapplied} transaction${reapplied === 1 ? "" : "s"}`);
      if (pairsNew > 0) parts.push(`matched ${pairsNew} transfer pair${pairsNew === 1 ? "" : "s"}`);
      if (parts.length > 0) {
        showToast(`Updated: ${parts.join(" & ")}.`, { tone: "ok" });
      } else {
        const pairNote = totalPairs > 0
          ? ` (${totalPairs} transfer pair${totalPairs === 1 ? "" : "s"} already matched)`
          : "";
        showToast(`All unlocked transactions are up to date${pairNote}.`);
      }
      await actions.refreshAll();
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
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

  // Demo seed & Clear sample banner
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
  $("clear-sample-btn").addEventListener("click", async () => {
    await api("/api/data/clear", { method: "POST", body: { scope: "sample" } });
    showToast("Sample data cleared.");
    await actions.refreshAll();
  });
}
