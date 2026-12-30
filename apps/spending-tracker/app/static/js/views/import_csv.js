import { readSSEStream, scrollIntoViewSafe, tbIcon } from "toolbox-ui";
import { fmtUsd } from "../../charts.js";
import { api, tzHeaders } from "../api.js";
import { $, confirmAction, formatBadgeLabel, llcLabel, scopeLabel, showToast } from "../dom.js";
import { buildCategoryPickerOptions, createCategoryPicker } from "../picker.js";
import { actions, state } from "../state.js";
import { runMatchTransfers } from "./triage.js";

// ── CSV Upload Handler & Multi-Bank Auto-Account Detection (S5) ───────────────

const CSV_DIALECT_LABELS = {
  chase_credit_card: "Chase Credit Card",
  chase_checking: "Chase Checking",
  schwab_checking: "Schwab Checking",
  schwab_brokerage_cash: "Schwab Brokerage",
  generic_csv: "Generic CSV",
};

function parseCsvLineQuick(line) {
  const cells = [];
  let cur = "";
  let inQuotes = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (ch === '"') {
      if (inQuotes && line[i + 1] === '"') {
        cur += '"';
        i += 1;
      } else {
        inQuotes = !inQuotes;
      }
    } else if (ch === "," && !inQuotes) {
      cells.push(cur);
      cur = "";
    } else {
      cur += ch;
    }
  }
  cells.push(cur);
  return cells;
}

function normCsvHeader(cell) {
  return String(cell || "").replace(/^\ufeff/, "").trim().toLowerCase().replace(/\s+/g, " ");
}

function extractMaskDigits(str) {
  const digits = String(str || "").replace(/\D/g, "");
  return digits.length >= 4 ? digits.slice(-4) : "";
}

function textContainsMask(haystack, mask4) {
  if (!mask4 || !haystack) return false;
  const escaped = mask4.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  // Match 4-digit mask preceded by start, non-digit, or X/x/* mask prefix (e.g. Chase4120, XXXX3055, ...3055)
  const rx = new RegExp(`(?:^|[^0-9]|[xX*]{2,}|chase)${escaped}(?:[^0-9]|$)`, "i");
  return rx.test(haystack);
}

async function inspectCsvFileHeader(file) {
  let snippet = "";
  try {
    snippet = await file.slice(0, 4096).text();
  } catch {
    snippet = "";
  }
  const lines = snippet.replace(/^\ufeff/, "").split(/\r?\n/).filter((l) => l.trim());
  let headerIdx = -1;
  let dialect = "";

  const hasAll = (set, req) => req.every((c) => set.has(c));
  const hasAny = (set, opts) => opts.some((c) => set.has(c));

  for (let i = 0; i < Math.min(15, lines.length); i += 1) {
    const cols = new Set(parseCsvLineQuick(lines[i]).map(normCsvHeader).filter(Boolean));
    if (!cols.size) continue;
    if (hasAll(cols, ["transaction date", "post date", "description", "amount"])) {
      headerIdx = i;
      dialect = "chase_credit_card";
      break;
    }
    if (hasAll(cols, ["details", "posting date", "description", "amount"]) || hasAll(cols, ["posting date", "description", "debit", "credit"])) {
      headerIdx = i;
      dialect = "chase_checking";
      break;
    }
    if (hasAll(cols, ["date", "description", "withdrawal", "deposit"])) {
      headerIdx = i;
      dialect = "schwab_checking";
      break;
    }
    if (hasAll(cols, ["date", "action", "description", "amount"]) && (cols.has("symbol") || cols.has("fees & comm"))) {
      headerIdx = i;
      dialect = "schwab_brokerage_cash";
      break;
    }
    const hasDate = hasAny(cols, ["date", "tx date", "transaction date", "posting date", "post date"]);
    const hasDesc = hasAny(cols, ["description", "merchant", "payee", "name", "memo", "details"]);
    const hasAmt = cols.has("amount") || hasAll(cols, ["debit", "credit"]) || hasAll(cols, ["withdrawal", "deposit"]);
    if (hasDate && hasDesc && hasAmt) {
      headerIdx = i;
      dialect = "generic_csv";
      break;
    }
  }

  const preamble = headerIdx > 0 ? lines.slice(0, headerIdx).join(" ") : "";
  return { file, name: file.name || "import.csv", dialect, preamble };
}

function isAccountCompatibleWithDialect(acc, dialect) {
  if (!dialect || dialect === "generic_csv") return true;
  const instLow = String(acc.institution || "").toLowerCase();
  const nameLow = String(acc.name || "").toLowerCase();
  const acctType = String(acc.account_type || "checking");
  const isSchwab = instLow.includes("schwab") || nameLow.includes("schwab");
  const isChase = instLow.includes("chase") || nameLow.includes("chase");

  if (dialect === "chase_credit_card") return !isSchwab && acctType === "credit_card";
  if (dialect === "chase_checking") return !isSchwab && acctType !== "credit_card";
  if (dialect.startsWith("schwab_")) return !isChase && acctType !== "credit_card";
  return true;
}

function matchAccountForCsv(info, accounts, fallbackAccountId) {
  if (!accounts.length) {
    return { accountId: "", confident: false, reason: "No Accounts Configured", compatibleCount: 0 };
  }
  const fnameLow = info.name.toLowerCase();
  const searchText = `${info.name} ${info.preamble}`;
  const compatible = accounts.filter((a) => isAccountCompatibleWithDialect(a, info.dialect));

  if (!compatible.length) {
    return {
      accountId: fallbackAccountId || accounts[0].id,
      confident: false,
      reason: info.dialect ? `No Matching ${CSV_DIALECT_LABELS[info.dialect] || info.dialect}` : "Select Account",
      compatibleCount: 0,
    };
  }

  const scored = compatible.map((acc) => {
    let score = 10;
    const reasons = [];
    const instLow = String(acc.institution || "").toLowerCase();
    const nameLow = String(acc.name || "").toLowerCase();
    const mask4 = extractMaskDigits(acc.account_mask);

    if (mask4 && textContainsMask(searchText, mask4)) {
      score += 60;
      reasons.push(`Matched ****${mask4}`);
    }
    if (info.dialect === "chase_credit_card" && (instLow.includes("chase") || nameLow.includes("chase"))) {
      score += 18;
    } else if (info.dialect === "chase_checking" && (instLow.includes("chase") || nameLow.includes("chase")) && acc.account_type === "checking") {
      score += 18;
    } else if (info.dialect === "schwab_checking" && (instLow.includes("schwab") || nameLow.includes("schwab")) && acc.account_type === "checking") {
      score += 18;
    } else if (info.dialect === "schwab_brokerage_cash") {
      if (acc.account_type === "brokerage_cash") score += 28;
      if (instLow.includes("schwab") || nameLow.includes("schwab")) score += 12;
    }
    if (/\b(llc|business|biz)\b/i.test(fnameLow) && acc.entity_scope === "llc") {
      score += 14;
      reasons.push(`${llcLabel()} Filename`);
    } else if (/\bpersonal\b/i.test(fnameLow) && acc.entity_scope === "personal") {
      score += 10;
      reasons.push("Personal Filename");
    }
    if (acc.id === fallbackAccountId) {
      score += 2;
    }
    return { acc, score, maskMatched: reasons.some((r) => r.startsWith("Matched")), reason: reasons[0] || "" };
  });

  scored.sort((a, b) => b.score - a.score);
  const top = scored[0];
  const runnerUp = scored[1];
  const uniqueCompatible = compatible.length === 1;
  const clearLead = !runnerUp || (top.score - runnerUp.score >= 10);
  const confident = Boolean(top.maskMatched || uniqueCompatible || (info.dialect === "generic_csv" && top.acc.id === fallbackAccountId) || clearLead);

  let reason = top.reason;
  if (!reason) {
    if (uniqueCompatible && info.dialect && info.dialect !== "generic_csv") {
      reason = `Auto-Matched ${CSV_DIALECT_LABELS[info.dialect]}`;
    } else if (info.dialect === "generic_csv") {
      reason = "Selected Account";
    } else if (!confident) {
      reason = "Confirm Account";
    } else {
      reason = `Matched ${CSV_DIALECT_LABELS[info.dialect] || "CSV"}`;
    }
  }
  return {
    accountId: top.acc.id,
    confident,
    reason,
    compatibleCount: compatible.length,
  };
}

export function renderCsvRoutingPanel() {
  const panel = $("csv-routing-panel");
  const list = $("csv-routing-list");
  const titleEl = $("csv-routing-title");
  const importBtn = $("csv-routing-import-btn");
  if (!panel || !list) return;

  const routes = state.pendingCsvRoutes || [];
  if (!routes.length) {
    panel.hidden = true;
    list.replaceChildren();
    return;
  }

  panel.hidden = false;
  const uniqueAccounts = new Set(routes.map((r) => r.accountId).filter(Boolean));
  if (titleEl) {
    titleEl.textContent = `Route ${routes.length} CSV file${routes.length === 1 ? "" : "s"} across ${uniqueAccounts.size} account${uniqueAccounts.size === 1 ? "" : "s"}`;
  }
  if (importBtn) {
    importBtn.textContent = `Import ${routes.length} File${routes.length === 1 ? "" : "s"}`;
    importBtn.disabled = routes.some((r) => !r.accountId);
  }

  list.replaceChildren();
  routes.forEach((route, idx) => {
    const row = document.createElement("div");
    row.className = "csv-routing-row";

    const fBox = document.createElement("div");
    fBox.className = "csv-routing-file";
    const nameEl = document.createElement("div");
    nameEl.className = "csv-routing-name";
    nameEl.textContent = route.name;
    nameEl.title = route.name;

    const badges = document.createElement("div");
    badges.className = "row-inline";
    if (route.dialect) {
      const dPill = document.createElement("span");
      dPill.className = "pill";
      dPill.textContent = CSV_DIALECT_LABELS[route.dialect] || route.dialect;
      badges.append(dPill);
    }
    const rPill = document.createElement("span");
    rPill.className = `pill ${route.confident ? "pill-ok" : "pill-warm"}`;
    rPill.textContent = route.reason || "Select Account";
    badges.append(rPill);
    fBox.append(nameEl, badges);

    const ctrls = document.createElement("div");
    ctrls.className = "csv-routing-controls";
    const sel = document.createElement("select");
    sel.className = "select-sm";
    sel.setAttribute("aria-label", `Target account for ${route.name}`);
    for (const acc of state.accounts) {
      const maskPart = acc.account_mask ? ` ${acc.account_mask}` : "";
      const opt = new Option(`${acc.name}${maskPart} (${scopeLabel(acc.entity_scope)})`, acc.id);
      if (acc.id === route.accountId) opt.selected = true;
      sel.append(opt);
    }
    sel.addEventListener("change", () => {
      route.accountId = sel.value;
      route.confident = isAccountCompatibleWithDialect(
        state.accounts.find((a) => a.id === sel.value) || {},
        route.dialect,
      );
      route.reason = route.confident ? "Selected Manually" : "Format Mismatch";
      renderCsvRoutingPanel();
    });

    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
    rmBtn.setAttribute("aria-label", `Remove ${route.name} from import queue`);
    rmBtn.append(tbIcon("close"));
    rmBtn.addEventListener("click", () => {
      state.pendingCsvRoutes.splice(idx, 1);
      renderCsvRoutingPanel();
    });

    ctrls.append(sel, rmBtn);
    row.append(fBox, ctrls);
    list.append(row);
  });
}

function renderImportSummaryBanner(summary, accountCount = 1) {
  const banner = $("import-result-banner");
  if (!banner) return;
  banner.hidden = false;
  banner.replaceChildren();
  const strong = document.createElement("strong");
  const acctPart = accountCount > 1 ? ` across ${accountCount} accounts` : "";
  const xferPart = summary.matched_transfer_pairs > 0
    ? ` · Auto-matched ${summary.matched_transfer_pairs} cross-account transfer pair(s)`
    : "";
  strong.textContent = `Imported ${summary.rows_inserted} new transactions${acctPart} (${summary.rows_duplicate} duplicates skipped, ${summary.rows_skipped} non-cash rows skipped)${xferPart}.`;
  banner.append(strong);
  if (summary.uncategorized_merchant_groups > 0) {
    const row = document.createElement("div");
    row.className = "row-inline";
    const txt = document.createElement("span");
    txt.textContent = `${summary.uncategorized_merchant_groups} unrecognized merchant group(s) ready for parallel Helium categorization.`;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-primary btn-sm";
    btn.textContent = "Run AI Categorize Unknowns";
    btn.addEventListener("click", () => launchInlineCategorizer({ autoStart: true }));
    row.append(txt, btn);
    banner.append(row);
  }
}

async function uploadCsvBatchesByAccount(batches) {
  const banner = $("import-result-banner");
  const totalFiles = batches.reduce((acc, b) => acc + b.files.length, 0);
  banner.hidden = false;
  banner.textContent = `Importing ${totalFiles} CSV file(s) across ${batches.length} account(s)...`;

  const agg = {
    files_processed: 0,
    rows_inserted: 0,
    rows_duplicate: 0,
    rows_skipped: 0,
    matched_transfer_pairs: 0,
    uncategorized_merchant_groups: 0,
  };
  const errors = [];

  for (const batch of batches) {
    const fd = new FormData();
    fd.append("account_id", batch.accountId);
    for (const f of batch.files) fd.append("files", f);
    try {
      const res = await api("/api/imports/csv", { method: "POST", body: fd });
      const s = res.summary || {};
      agg.files_processed += Number(s.files_processed || batch.files.length);
      agg.rows_inserted += Number(s.rows_inserted || 0);
      agg.rows_duplicate += Number(s.rows_duplicate || 0);
      agg.rows_skipped += Number(s.rows_skipped || 0);
      agg.matched_transfer_pairs += Number(s.matched_transfer_pairs || 0);
      agg.uncategorized_merchant_groups = Number(s.uncategorized_merchant_groups || 0);
    } catch (err) {
      const acc = state.accounts.find((a) => a.id === batch.accountId);
      errors.push(`${acc?.name || "Account"}: ${err.message}`);
    }
  }

  if (errors.length && agg.files_processed === 0) {
    banner.textContent = `Import error: ${errors.join(" | ")}`;
    showToast(errors[0], { tone: "danger" });
  } else {
    renderImportSummaryBanner(agg, batches.length);
    if (errors.length) {
      const errNote = document.createElement("div");
      errNote.className = "text-danger";
      errNote.textContent = `Some files failed: ${errors.join(" | ")}`;
      banner.append(errNote);
    }
    showToast(`Imported ${agg.rows_inserted} new transactions.`, { tone: errors.length ? "warm" : "ok" });
    await actions.refreshAll();
  }
}

export async function executeRoutedCsvImport() {
  const routes = state.pendingCsvRoutes || [];
  if (!routes.length) return;
  const byAccount = new Map();
  for (const r of routes) {
    if (!r.accountId) continue;
    if (!byAccount.has(r.accountId)) byAccount.set(r.accountId, []);
    byAccount.get(r.accountId).push(r.file);
  }
  const batches = [...byAccount.entries()].map(([accountId, files]) => ({ accountId, files }));
  state.pendingCsvRoutes = [];
  renderCsvRoutingPanel();
  await uploadCsvBatchesByAccount(batches);
}

export async function handleCsvUpload(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  if (!state.accounts.length) {
    showToast("Add an account first before importing CSVs.", { tone: "warm" });
    $("csv-file-input").value = "";
    return;
  }

  const acctSelect = $("import-account-select");
  const currentAcctId = acctSelect.value || state.accounts[0]?.id || "";

  try {
    const inspected = await Promise.all(files.map(inspectCsvFileHeader));
    const routed = inspected.map((info) => {
      const match = matchAccountForCsv(info, state.accounts, currentAcctId);
      return { ...info, ...match };
    });

    const distinctTargets = new Set(routed.map((r) => r.accountId).filter(Boolean));
    const allConfident = routed.every((r) => r.confident);

    // Mixed multi-bank batch OR uncertain format/account conflict -> show 1-click routed mapping strip
    if (distinctTargets.size > 1 || !allConfident) {
      state.pendingCsvRoutes = routed;
      renderCsvRoutingPanel();
      showToast(
        distinctTargets.size > 1
          ? `Detected ${distinctTargets.size} accounts across ${files.length} files — click Import to upload.`
          : "Confirm the target account below before importing.",
        { tone: "ok" },
      );
      return;
    }

    // Unambiguous single-account match: auto-select dropdown if switched and upload directly
    const targetId = [...distinctTargets][0] || currentAcctId;
    if (targetId && targetId !== currentAcctId) {
      acctSelect.value = targetId;
      const targetAcc = state.accounts.find((a) => a.id === targetId);
      if (targetAcc) {
        showToast(`Auto-selected ${targetAcc.name} (${routed[0].reason || "matched CSV"}).`);
      }
    }
    state.pendingCsvRoutes = [];
    renderCsvRoutingPanel();
    await uploadCsvBatchesByAccount([{ accountId: targetId, files }]);
  } finally {
    $("csv-file-input").value = "";
  }
}

// ── Persistent Inline AI Categorizer Review Panel ─────────────────────────────

export function renderAiCategorizeCard() {
  const card = $("ai-categorize-card");
  const uncatCnt = state.overview?.triage?.uncategorized_total_count || 0;
  const savedCnt = state.swarmSuggestions.length;
  const shouldShow = state.swarmRunning || savedCnt > 0;
  card.hidden = !shouldShow;
  if (!shouldShow) return;

  const aiCountPill = $("ai-cat-count-pill");
  aiCountPill.className = `pill ${state.swarmRunning ? "pill-warm" : "pill-accent"}`;
  if (state.swarmRunning) {
    const dot = document.createElement("span");
    dot.className = "badge-dot";
    const lblSpan = document.createElement("span");
    lblSpan.textContent = "Workers Running…";
    aiCountPill.replaceChildren(dot, lblSpan);
  } else {
    aiCountPill.textContent = `${savedCnt} Saved Suggestion${savedCnt === 1 ? "" : "s"}`;
  }
  $("categorize-results-wrap").classList.toggle("is-busy", state.swarmRunning);
  const startSwarmBtn = $("cat-start-swarm-btn");
  if (startSwarmBtn) {
    const startLbl = startSwarmBtn.querySelector("span");
    const nextLbl = savedCnt > 0 ? "Re-run on Unknowns" : "Run AI Categorize";
    if (startLbl) startLbl.textContent = nextLbl;
    else startSwarmBtn.replaceChildren(tbIcon("robot"), Object.assign(document.createElement("span"), { textContent: nextLbl }));
    startSwarmBtn.hidden = state.swarmRunning || uncatCnt === 0;
  }
  $("cat-cancel-swarm-btn").hidden = !state.swarmRunning;
  $("cat-clear-all-btn").hidden = state.swarmRunning || savedCnt === 0;

  $("ai-cat-body").hidden = !state.aiCatExpanded;
  $("toggle-ai-cat-body-btn").textContent = state.aiCatExpanded ? "Collapse" : "Expand";
  $("toggle-ai-cat-body-btn").setAttribute("aria-expanded", String(state.aiCatExpanded));

  renderCategorizeSuggestions();
}

export async function launchInlineCategorizer({ autoStart = false } = {}) {
  actions.switchTab("import");
  state.aiCatExpanded = true;
  const card = $("ai-categorize-card");
  card.hidden = false;
  $("ai-cat-body").hidden = false;
  $("toggle-ai-cat-body-btn").textContent = "Collapse";
  $("toggle-ai-cat-body-btn").setAttribute("aria-expanded", "true");
  scrollIntoViewSafe(card, { behavior: "smooth", block: "start" });

  if (state.swarmRunning) {
    showToast("AI categorization workers are already running — watch the progress bar above.");
    return;
  }

  // Always auto-run if requested or if no saved suggestions exist yet; if saved suggestions exist,
  // check whether new uncategorized merchant groups arrived and run automatically if so.
  if (!autoStart && state.swarmSuggestions.length > 0) {
    try {
      const info = await api("/api/categorize/unknowns");
      if (info.total_groups <= state.swarmSuggestions.length) {
        renderAiCategorizeCard();
        showToast("Showing your saved AI suggestions — click 'Re-run on Unknowns' to refresh.");
        return;
      }
    } catch {
      // fall through and run swarm
    }
  }

  await startCategorizeSwarm();
}

export async function startCategorizeSwarm() {
  if (state.swarmRunning) return;
  state.swarmRunning = true;
  state.aiCatExpanded = true;
  const card = $("ai-categorize-card");
  card.hidden = false;
  $("ai-cat-body").hidden = false;
  $("cat-start-swarm-btn").hidden = true;
  $("cat-cancel-swarm-btn").hidden = false;
  $("cat-clear-all-btn").hidden = true;
  const aiCountPill = $("ai-cat-count-pill");
  aiCountPill.className = "pill pill-warm";
  const runDot = document.createElement("span");
  runDot.className = "badge-dot";
  const runLabel = document.createElement("span");
  runLabel.textContent = "Workers Running…";
  aiCountPill.replaceChildren(runDot, runLabel);

  const progress = $("categorize-progress-box");
  progress.hidden = false;
  progress.textContent = "Checking unrecognized merchants and launching parallel Helium workers...";

  let completedChunks = 0;
  let totalChunks = 1;
  let webLookups = 0;

  try {
    const info = await api("/api/categorize/unknowns");
    if (info.total_groups === 0) {
      progress.textContent = "All expense transactions are already categorized!";
      return;
    }
    progress.textContent =
      `Found ${info.total_groups} unrecognized merchant group(s) across ${info.total_transactions} transactions. ` +
      `Dispatching ${info.planned_chunks} chunk(s) across up to ${info.max_workers} parallel ${info.model} workers...`;

    const resp = await fetch("/api/categorize/swarm", {
      method: "POST",
      credentials: "same-origin",
      headers: tzHeaders(),
    });
    if (!resp.ok) throw new Error(`Swarm failed (${resp.status})`);

    await readSSEStream(resp, (evType, payload) => {
      if (!payload || typeof payload !== "object") return;
      if (evType === "swarm_start") {
        totalChunks = payload.total_chunks;
        progress.textContent = `Swarm active: ${payload.max_workers} parallel ${payload.model} worker(s) processing ${payload.total_merchants} merchants in ${totalChunks} chunk(s)...`;
      } else if (evType === "chunk_step") {
        webLookups += 1;
        progress.textContent = `Workers running (${completedChunks}/${totalChunks} chunks done · ${webLookups} web lookups · checking: ${payload.detail || "merchant"})...`;
      } else if (evType === "chunk_done") {
        completedChunks += 1;
        progress.textContent = `Workers running: ${completedChunks}/${totalChunks} chunks done (${payload.classified_count} classified in chunk ${payload.chunk_index + 1})...`;
      } else if (evType === "chunk_error") {
        completedChunks += 1;
        progress.textContent = `Worker ${payload.chunk_index + 1} error: ${payload.error} (${completedChunks}/${totalChunks})`;
      } else if (evType === "error") {
        progress.textContent = `Error: ${payload.error}`;
      } else if (evType === "done") {
        state.swarmSuggestions = payload.suggestions || [];
        const errSuffix = (payload.errors || []).length ? ` (${payload.errors.length} worker warning(s))` : "";
        progress.textContent = `Saved in ${payload.duration_seconds}s using ${payload.model}: ${state.swarmSuggestions.length} suggestion(s) ready to review${errSuffix}.`;
      }
    });
  } catch (err) {
    progress.textContent = `Swarm interrupted: ${err.message}`;
  } finally {
    state.swarmRunning = false;
    renderAiCategorizeCard();
    await actions.refreshAll();
  }
}

export function renderCategorizeSuggestions() {
  const wrap = $("categorize-results-wrap");
  const tbody = $("categorize-results-tbody");
  const filterIn = $("cat-filter-input");
  const prevFilter = filterIn ? filterIn.value : "";
  tbody.replaceChildren();
  if (!state.swarmSuggestions.length) {
    wrap.hidden = true;
    return;
  }
  wrap.hidden = false;

  state.swarmSuggestions.forEach((s, idx) => {
    const tr = document.createElement("tr");
    tr.dataset.idx = String(idx);
    tr.dataset.search = `${s.clean_name} ${s.sample_description} ${s.rule_pattern} ${s.reason || ""} ${s.entity_scope}`.toLowerCase();
    if (prevFilter.trim() && !tr.dataset.search.includes(prevFilter.trim().toLowerCase())) {
      tr.hidden = true;
    }

    const tdChk = document.createElement("td");
    tdChk.className = "cell-apply";
    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.className = "cat-row-check";
    chk.checked = s.confidence !== "low";
    chk.setAttribute("aria-label", `Apply suggestion for ${s.clean_name}`);
    chk.addEventListener("change", updateCatSelectionCount);
    tdChk.append(chk);

    const tdMerch = document.createElement("td");
    const mBox = document.createElement("div");
    mBox.className = "cat-merchant-cell";
    const mTop = document.createElement("div");
    mTop.className = "row-inline";
    const nm = document.createElement("strong");
    nm.textContent = s.clean_name;
    const inspectBtn = document.createElement("button");
    inspectBtn.type = "button";
    inspectBtn.className = "cat-inspect-btn";
    inspectBtn.title = "Inspect and optionally edit the exact transactions in this group";
    inspectBtn.textContent = `Inspect ${s.tx_count} row${s.tx_count === 1 ? "" : "s"}`;
    inspectBtn.addEventListener("click", () => actions.openInspectRowsDialog(s));
    mTop.append(nm, inspectBtn);
    const sub = document.createElement("div");
    sub.className = "tx-raw";
    sub.textContent = `${s.tx_count} tx · ${fmtUsd(s.total_usd)} · ${s.sample_description}`;
    mBox.append(mTop, sub);
    tdMerch.append(mBox);

    const tdScope = document.createElement("td");
    const sp = document.createElement("span");
    sp.className = `pill ${s.entity_scope === "llc" ? "pill-llc" : ""}`;
    sp.textContent = scopeLabel(s.entity_scope);
    tdScope.append(sp);

    const tdCat = document.createElement("td");
    const initVal = ["transfer", "tax", "income"].includes(s.flow_kind)
      ? `__flow:${s.flow_kind}`
      : (s.category_slug || "");
    const picker = createCategoryPicker({
      options: buildCategoryPickerOptions(s.entity_scope, { valueKey: "slug", includeFlows: true }),
      value: initVal,
      ariaLabel: `Category or flow for ${s.clean_name}`,
      extraClass: "cat-row-slug",
      onChange: (_val, _opt, changed) => {
        if (changed && !chk.checked) {
          chk.checked = true;
          updateCatSelectionCount();
        }
      },
    });
    tdCat.append(picker);

    const tdRule = document.createElement("td");
    const ruleWrap = document.createElement("label");
    ruleWrap.className = "cat-rule-cell";
    const hasSafeRule = Boolean((s.rule_pattern || "").trim());
    const ruleChk = document.createElement("input");
    ruleChk.type = "checkbox";
    ruleChk.className = "cat-row-saverule";
    ruleChk.checked = hasSafeRule && Boolean(s.save_rule);
    ruleChk.disabled = !hasSafeRule;
    const patSpan = document.createElement("span");
    patSpan.className = hasSafeRule ? "tx-raw" : "muted";
    patSpan.style.fontSize = hasSafeRule ? "" : "0.76rem";
    patSpan.textContent = hasSafeRule ? s.rule_pattern : "One-time only (opaque)";
    ruleWrap.append(ruleChk, patSpan);
    tdRule.append(ruleWrap);

    const tdConf = document.createElement("td");
    const confBox = document.createElement("div");
    confBox.className = "cat-conf-cell";
    const confHead = document.createElement("div");
    confHead.className = "cat-conf-head";
    const confPill = document.createElement("span");
    confPill.className = `pill ${s.confidence === "high" ? "pill-ok" : s.confidence === "low" ? "pill-warm" : ""}`;
    confPill.textContent = formatBadgeLabel(s.confidence || "medium");
    confHead.append(confPill);
    if (s.id) {
      const disBtn = document.createElement("button");
      disBtn.type = "button";
      disBtn.className = "btn-icon btn-icon-ghost";
      disBtn.title = "Dismiss this suggestion";
      disBtn.setAttribute("aria-label", "Dismiss this suggestion");
      disBtn.append(tbIcon("close"));
      disBtn.addEventListener("click", async () => {
        await api(`/api/categorize/suggestions/${s.id}`, { method: "DELETE" });
        state.swarmSuggestions = state.swarmSuggestions.filter((x) => x.id !== s.id);
        renderAiCategorizeCard();
      });
      confHead.append(disBtn);
    }
    const rsn = document.createElement("div");
    rsn.className = "muted";
    rsn.style.fontSize = "0.78rem";
    rsn.textContent = s.reason || "";
    confBox.append(confHead, rsn);
    tdConf.append(confBox);

    tr.append(tdChk, tdMerch, tdScope, tdCat, tdRule, tdConf);
    tbody.append(tr);
  });
  updateCatSelectionCount();
}

export function updateCatSelectionCount() {
  const checked = document.querySelectorAll(".cat-row-check:checked").length;
  $("cat-selection-count").textContent = `${checked} of ${state.swarmSuggestions.length} selected`;
  $("cat-apply-btn").disabled = checked === 0;
}

export async function applyCategorizeSuggestions() {
  const items = [];
  for (const tr of $("categorize-results-tbody").querySelectorAll("tr")) {
    const idx = Number(tr.dataset.idx);
    const s = state.swarmSuggestions[idx];
    if (!tr.querySelector(".cat-row-check")?.checked) continue;
    const pickerEl = tr.querySelector(".cat-row-slug");
    const val = pickerEl?.getValue ? pickerEl.getValue() : (pickerEl?.dataset?.value || "");
    let flowKind = "expense";
    let catSlug = val;
    if (val.startsWith("__flow:")) {
      flowKind = val.slice(7);
      catSlug = "";
    }
    items.push({
      merchant_key: s.merchant_key,
      clean_name: s.clean_name,
      flow_kind: flowKind,
      category_slug: catSlug,
      entity_scope: s.entity_scope,
      rule_pattern: s.rule_pattern,
      save_rule: Boolean(tr.querySelector(".cat-row-saverule")?.checked),
    });
  }
  if (!items.length) return;
  try {
    const res = await api("/api/categorize/apply", { method: "POST", body: { items } });
    const remaining = Math.max(0, state.swarmSuggestions.length - items.length);
    const remTxt = remaining > 0 ? ` (${remaining} left saved for later)` : "";
    showToast(`Applied ${res.transactions_updated} transactions and saved ${res.rules_saved} rules${remTxt}.`);
    await actions.refreshAll();
  } catch (err) {
    showToast(err.message);
  }
}

export function wireImportEvents() {
  // Dropzone & CSV upload
  const dz = $("csv-dropzone");
  const fileIn = $("csv-file-input");
  dz.addEventListener("click", () => fileIn.click());
  dz.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileIn.click();
    }
  });
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("dragover");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragover");
    handleCsvUpload(e.dataTransfer.files);
  });
  fileIn.addEventListener("change", () => handleCsvUpload(fileIn.files));
  $("csv-routing-cancel-btn")?.addEventListener("click", () => {
    state.pendingCsvRoutes = [];
    renderCsvRoutingPanel();
  });
  $("csv-routing-import-btn")?.addEventListener("click", executeRoutedCsvImport);

  // Quick account presets
  const PRESETS = {
    chase_personal_checking: { name: "Chase Personal Checking", institution: "Chase", account_type: "checking", entity_scope: "personal" },
    chase_cc: { name: "Chase Credit Card", institution: "Chase", account_type: "credit_card", entity_scope: "personal" },
    chase_llc_checking: { name: "Chase LLC Checking", institution: "Chase", account_type: "checking", entity_scope: "llc" },
    schwab_checking: { name: "Schwab Checking", institution: "Schwab", account_type: "checking", entity_scope: "personal" },
  };
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-preset]")).forEach((btn) => {
    btn.addEventListener("click", async () => {
      const p = PRESETS[btn.dataset.preset];
      if (!p) return;
      await api("/api/accounts", { method: "POST", body: p });
      showToast(`Added ${p.name}.`);
      await actions.refreshAll();
    });
  });

  $("import-match-transfers-btn").addEventListener("click", runMatchTransfers);

  // AI Categorizer controls
  $("cat-start-swarm-btn").addEventListener("click", startCategorizeSwarm);
  $("cat-cancel-swarm-btn").addEventListener("click", async () => {
    await api("/api/categorize/cancel", { method: "POST" });
    showToast("Stopped categorization workers.");
  });
  $("cat-clear-all-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Clear saved AI suggestions?",
      body: "This removes all pending AI categorization suggestions. You can re-run AI Categorize anytime.",
      confirmLabel: "Clear All",
      danger: true,
    });
    if (!ok) return;
    await api("/api/categorize/suggestions/clear", { method: "POST" });
    state.swarmSuggestions = [];
    $("categorize-progress-box").hidden = true;
    renderAiCategorizeCard();
    showToast("Cleared saved AI suggestions.");
  });
  $("toggle-ai-cat-body-btn").addEventListener("click", () => {
    state.aiCatExpanded = !state.aiCatExpanded;
    renderAiCategorizeCard();
  });
  $("cat-apply-btn").addEventListener("click", applyCategorizeSuggestions);
  $("cat-select-all-btn").addEventListener("click", () => {
    /** @type {NodeListOf<HTMLInputElement>} */ (document.querySelectorAll(".cat-row-check")).forEach((c) => { c.checked = true; });
    updateCatSelectionCount();
  });
  $("cat-select-high-btn").addEventListener("click", () => {
    /** @type {NodeListOf<HTMLTableRowElement>} */ (document.querySelectorAll("#categorize-results-tbody tr")).forEach((tr) => {
      const s = state.swarmSuggestions[Number(tr.dataset.idx)];
      const chk = /** @type {HTMLInputElement | null} */ (tr.querySelector(".cat-row-check"));
      if (chk) chk.checked = Boolean(s && s.confidence !== "low");
    });
    updateCatSelectionCount();
  });
  $("cat-select-none-btn").addEventListener("click", () => {
    /** @type {NodeListOf<HTMLInputElement>} */ (document.querySelectorAll(".cat-row-check")).forEach((c) => { c.checked = false; });
    updateCatSelectionCount();
  });
  $("cat-filter-input").addEventListener("input", (e) => {
    const q = e.target.value.trim().toLowerCase();
    for (const tr of $("categorize-results-tbody").querySelectorAll("tr")) {
      tr.hidden = Boolean(q) && !(tr.dataset.search || "").includes(q);
    }
  });
}
