/* Giving Planner — Multi-File Schwab CSV Dropzone Preview, Column Mapping & Commit */

import { closeDialog } from "toolbox-ui";
import { fmtExactUsd } from "../charts.js";
import { apiFetch } from "./api.js";
import { $, openModal, showToast } from "./dom.js";
import { appHooks, state } from "./state.js";

export function openCsvImportModal() {
  const modal = $("csv-import-modal");
  if (modal && !modal.open) openModal(modal);
}

let _importPreviewSeq = 0;

export function buildImportFormData(files, columnMap = null) {
  const fd = new FormData();
  for (const f of files || []) fd.append("files", f);
  if (columnMap && typeof columnMap === "object" && Object.keys(columnMap).length) {
    fd.append("column_map", JSON.stringify(columnMap));
  }
  return fd;
}

export function clearPendingImport() {
  _importPreviewSeq += 1;
  state.pendingImportFiles = [];
  state.pendingImportPreviews = [];
  state.pendingImportColumnMap = null;
  const host = $("import-preview-host");
  if (host) {
    host.replaceChildren();
    host.hidden = true;
  }
  const input = $("csv-file-input");
  if (input) input.value = "";
}

export async function previewCsvFiles(fileList, columnMap = null) {
  const files = Array.from(fileList || []).filter((f) => f && f.size > 0);
  if (!files.length) return;
  const normalizedMap =
    columnMap && typeof columnMap === "object" && Object.keys(columnMap).length ? { ...columnMap } : null;
  const seq = ++_importPreviewSeq;
  state.pendingImportFiles = files;
  state.pendingImportPreviews = [];
  state.pendingImportColumnMap = normalizedMap;
  const fd = buildImportFormData(files, normalizedMap);

  const host = $("import-preview-host");
  host.hidden = false;
  const inspectingP = document.createElement("p");
  inspectingP.className = "muted";
  inspectingP.textContent = `Inspecting ${files.length} CSV file(s) locally…`;
  host.replaceChildren(inspectingP);
  try {
    const res = await apiFetch("/api/import/preview", { method: "POST", body: fd });
    if (seq !== _importPreviewSeq) return;
    state.pendingImportPreviews = res.files || [];
    renderImportPreview();
  } catch (err) {
    if (seq !== _importPreviewSeq) return;
    state.pendingImportPreviews = [];
    const errP = document.createElement("p");
    errP.className = "text-danger";
    errP.textContent = err.message || "Failed to inspect CSV files.";
    host.replaceChildren(errP);
  }
}

export function renderImportPreview() {
  const host = $("import-preview-host");
  host.replaceChildren();
  const previews = state.pendingImportPreviews;
  if (!previews.length) {
    host.hidden = true;
    return;
  }
  host.hidden = false;

  const stack = document.createElement("div");
  stack.style.cssText = "display:flex;flex-direction:column;gap:0.65rem;";
  let anyCommitable = false;
  let anyNeedsMapping = false;

  previews.forEach((p) => {
    const card = document.createElement("div");
    card.className = "preview-file-card";

    if (p.error) {
      const fnDiv = document.createElement("div");
      fnDiv.className = "strong";
      fnDiv.textContent = p.filename || "";
      const errDiv = document.createElement("div");
      errDiv.className = "text-danger";
      errDiv.textContent = p.error || "";
      card.append(fnDiv, errDiv);
      stack.append(card);
      return;
    }

    const stats = [];
    if (p.new_grants_count || p.duplicate_grants_count) {
      stats.push(`${p.new_grants_count} new grant(s) (${p.duplicate_grants_count} dup skipped)`);
    }
    if (p.backfill_dates_count) {
      stats.push(`${p.backfill_dates_count} exact date(s) will backfill existing DAF rows`);
    }
    if (p.new_contributions_count || p.duplicate_contributions_count) {
      stats.push(`${p.new_contributions_count} new contribution(s) (${p.duplicate_contributions_count} dup skipped)`);
    }
    if (p.checkpoint) {
      stats.push(`DAF balance snapshot ${fmtExactUsd(p.checkpoint.balance_usd)} as of ${p.checkpoint.as_of_date}`);
    }
    if (p.needs_mapping) {
      anyNeedsMapping = true;
    } else if (p.new_grants_count > 0 || p.new_contributions_count > 0 || p.backfill_dates_count > 0 || p.checkpoint) {
      anyCommitable = true;
    }

    const header = document.createElement("div");
    header.className = "row-inline";
    const fnStrong = document.createElement("strong");
    fnStrong.textContent = p.filename || "";
    const fmtPill = document.createElement("span");
    fmtPill.className = "pill pill-accent";
    fmtPill.textContent = p.detected_format || "";
    const statsSpan = document.createElement("span");
    statsSpan.className = "meta-inline";
    statsSpan.textContent = stats.join(" · ") || "No new rows detected";
    header.append(fnStrong, " ", fmtPill, " ", statsSpan);
    card.append(header);

    if (p.discovered_orgs?.length) {
      const orgsDiv = document.createElement("div");
      orgsDiv.className = "meta-inline";
      orgsDiv.textContent = `New organizations discovered (${p.discovered_orgs.length}): ${p.discovered_orgs.slice(0, 8).join(", ")}${p.discovered_orgs.length > 8 ? "…" : ""}`;
      card.append(orgsDiv);
    }

    for (const w of p.warnings || []) {
      const wd = document.createElement("div");
      wd.className = "meta-inline text-warm";
      wd.textContent = w;
      card.append(wd);
    }

    // Fallback interactive column mapper when dialect is unrecognized or already mapped
    const isMapped = p.detected_format === "mapped_csv";
    const hasParsedRows =
      p.new_grants_count > 0 ||
      p.duplicate_grants_count > 0 ||
      p.new_contributions_count > 0 ||
      p.duplicate_contributions_count > 0;
    if ((p.needs_mapping || isMapped) && p.headers?.length) {
      const renderMapper = () => {
        const mapWrap = document.createElement("div");
        mapWrap.className = "form-grid";
        const savedMap = state.pendingImportColumnMap || {};
        const makeSel = (labelTxt, idKey) => {
          const f = document.createElement("div");
          f.className = "field";
          const l = document.createElement("label");
          l.textContent = labelTxt;
          const s = document.createElement("select");
          s.dataset.mapKey = idKey;
          s.setAttribute("aria-label", labelTxt);
          s.append(new Option("— Skip —", ""));
          for (const h of p.headers) s.append(new Option(h, h));
          if (savedMap[idKey] && p.headers.includes(savedMap[idKey])) {
            s.value = savedMap[idKey];
          }
          f.append(l, s);
          return f;
        };
        mapWrap.append(
          makeSel("Date Column", "date"),
          makeSel("Charity / Organization Column", "organization"),
          makeSel("Amount Column", "amount"),
          makeSel("EIN Column (optional)", "ein"),
        );
        const applyMapBtn = document.createElement("button");
        applyMapBtn.type = "button";
        applyMapBtn.className = "btn btn-sm";
        applyMapBtn.textContent = "Preview with Column Map";
        applyMapBtn.addEventListener("click", () => {
          const cmap = { entry_kind: "grant" };
          mapWrap.querySelectorAll("select").forEach((s) => {
            if (s.value) cmap[s.dataset.mapKey] = s.value;
          });
          if (!cmap.date || !cmap.organization || !cmap.amount) {
            showToast({ message: "Select Date, Organization, and Amount columns first.", tone: "danger" });
            return;
          }
          previewCsvFiles(state.pendingImportFiles, cmap);
        });
        card.append(mapWrap, applyMapBtn);
      };

      if (p.needs_mapping || !hasParsedRows) {
        renderMapper();
      } else {
        const remapBtn = document.createElement("button");
        remapBtn.type = "button";
        remapBtn.className = "btn btn-sm";
        remapBtn.textContent = "Change Column Map";
        remapBtn.addEventListener("click", () => {
          remapBtn.remove();
          renderMapper();
        });
        card.append(remapBtn);
      }
    }

    stack.append(card);
  });

  const bar = document.createElement("div");
  bar.className = "row-inline";
  bar.style.justifyContent = "flex-end";

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn btn-sm";
  cancelBtn.textContent = "Cancel";
  cancelBtn.addEventListener("click", () => {
    clearPendingImport();
  });

  const commitBtn = document.createElement("button");
  commitBtn.type = "button";
  commitBtn.className = "btn btn-primary btn-sm";
  commitBtn.textContent = "Import Selected Files";
  commitBtn.disabled = !anyCommitable || anyNeedsMapping;
  commitBtn.addEventListener("click", async () => {
    commitBtn.disabled = true;
    commitBtn.textContent = "Importing…";
    try {
      const fd = buildImportFormData(state.pendingImportFiles, state.pendingImportColumnMap);
      const res = await apiFetch("/api/import/commit", { method: "POST", body: fd });
      const totG = (res.files || []).reduce((s, r) => s + (r.grants_inserted || 0), 0);
      const totC = (res.files || []).reduce((s, r) => s + (r.contributions_inserted || 0), 0);
      const totBf = (res.files || []).reduce((s, r) => s + (r.dates_backfilled || 0), 0);
      const ckptCnt = (res.files || []).filter((r) => r.checkpoint_saved).length;
      const parts = [];
      if (totG) parts.push(`${totG} grant(s)`);
      if (totC) parts.push(`${totC} contribution(s)`);
      if (totBf) parts.push(`${totBf} date(s) backfilled`);
      if (ckptCnt) parts.push(`${ckptCnt} balance snapshot`);
      showToast({ message: `Imported ${parts.join(", ") || "files"} successfully.` });
      clearPendingImport();
      const importModal = $("csv-import-modal");
      if (importModal?.open) closeDialog(importModal);
      await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
      commitBtn.disabled = false;
      commitBtn.textContent = "Import Selected Files";
    }
  });

  bar.append(cancelBtn, commitBtn);
  stack.append(bar);
  host.append(stack);
}

export function wireCsvDropzoneEvents() {
  $("open-csv-import-btn")?.addEventListener("click", () => {
    openCsvImportModal();
  });
  const dz = $("csv-dropzone");
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("drag-over");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("drag-over"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("drag-over");
    previewCsvFiles(e.dataTransfer?.files);
  });
  // Auto-open the CSV importer modal when dragging files over the Grants panel
  const ledgerPanel = $("panel-ledger");
  ledgerPanel?.addEventListener("dragenter", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    if ($("csv-import-modal")?.open) return;
    openCsvImportModal();
  });
  $("csv-file-input").addEventListener("change", (e) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (files.length) previewCsvFiles(files);
  });
}

const _IMPORT_FORMAT_LABELS = {
  schwab_daf_grants: "Schwab Grants",
  schwab_daf_contributions: "Schwab Contributions",
  schwab_daf_positions: "Schwab Positions",
  schwab_brokerage_daf_transfers: "Schwab Brokerage",
  schwab_daf_activity: "Schwab Activity",
  generic_giving_csv: "Generic CSV",
  mapped_csv: "Mapped CSV",
};

function _formatImportDialect(raw) {
  const key = String(raw || "").trim();
  if (!key) return "CSV";
  if (_IMPORT_FORMAT_LABELS[key]) return _IMPORT_FORMAT_LABELS[key];
  const cleaned = key.replace(/^custom:/, "");
  return cleaned
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

function _formatImportedAt(isoStr) {
  const raw = String(isoStr || "").trim();
  if (!raw) return "—";
  try {
    const dt = new Date(raw);
    if (Number.isNaN(dt.getTime())) return raw.slice(0, 16).replace("T", " ");
    const tz = state.suitePrefs?.timezone || undefined;
    return new Intl.DateTimeFormat("en-US", {
      timeZone: tz,
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    }).format(dt);
  } catch {
    return raw.slice(0, 16).replace("T", " ");
  }
}

function _formatBatchResults(batch) {
  const sum = batch.summary || {};
  /** @type {string[]} */
  const parts = [];
  const gIns = Number(sum.grants_inserted || 0);
  const cIns = Number(sum.contributions_inserted || 0);
  const backfilled = Number(sum.dates_backfilled || 0);
  const ckptSaved = Boolean(sum.checkpoint_saved);
  const rowsIns = Number(batch.rows_inserted || 0);
  const rowsDup = Number(batch.rows_duplicate || 0);
  const rowsSkip = Number(batch.rows_skipped || 0);

  if (gIns > 0) parts.push(`+${gIns} grant${gIns === 1 ? "" : "s"}`);
  if (cIns > 0) parts.push(`+${cIns} transfer${cIns === 1 ? "" : "s"}`);
  if (ckptSaved) parts.push("Balance saved");
  if (gIns === 0 && cIns === 0 && !ckptSaved && rowsIns > 0) {
    parts.push(`+${rowsIns} inserted`);
  }
  if (backfilled > 0) parts.push(`${backfilled} date${backfilled === 1 ? "" : "s"} backfilled`);
  if (rowsDup > 0) parts.push(`${rowsDup} dup`);
  if (rowsSkip > 0) parts.push(`${rowsSkip} skipped`);
  return parts.join(" · ") || "No new rows";
}

export function renderImportHistory() {
  const disc = $("import-history-disclosure");
  const tbody = $("import-history-tbody");
  const countEl = $("import-history-count");
  const latestEl = $("import-history-latest");
  if (!disc || !tbody) return;

  const batches = state.overview?.import_batches || [];
  if (!batches.length) {
    disc.hidden = true;
    tbody.replaceChildren();
    return;
  }

  disc.hidden = false;
  if (countEl) {
    (countEl.querySelector("span") || countEl).textContent = String(batches.length);
  }
  if (latestEl) {
    const newest = batches[0];
    latestEl.textContent = `Last: ${newest.filename || "CSV"} · ${_formatImportedAt(newest.imported_at)}`;
  }

  tbody.replaceChildren();
  for (const b of batches) {
    const tr = document.createElement("tr");

    const th = document.createElement("th");
    th.scope = "row";
    th.className = "tnum";
    th.textContent = _formatImportedAt(b.imported_at);

    const tdFile = document.createElement("td");
    tdFile.dataset.label = "File";
    tdFile.className = "import-history-file";
    tdFile.textContent = b.filename || "upload.csv";

    const tdFmt = document.createElement("td");
    tdFmt.dataset.label = "Format";
    const fmtBadge = document.createElement("span");
    fmtBadge.className = "tb-badge";
    fmtBadge.textContent = _formatImportDialect(b.detected_format);
    tdFmt.append(fmtBadge);

    const tdRes = document.createElement("td");
    tdRes.dataset.label = "Results";
    tdRes.className = "num";
    const resText = _formatBatchResults(b);
    const hasAdded = Number(b.rows_inserted || 0) > 0 || Number(b.summary?.dates_backfilled || 0) > 0;
    const resSpan = document.createElement("span");
    resSpan.className = hasAdded ? "text-ok" : "muted";
    resSpan.textContent = resText;
    tdRes.append(resSpan);

    tr.append(th, tdFile, tdFmt, tdRes);
    tbody.append(tr);
  }
}
