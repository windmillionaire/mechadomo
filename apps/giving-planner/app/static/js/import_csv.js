/* Giving Planner — Multi-File Schwab CSV Dropzone Preview, Column Mapping & Commit */

import { fmtExactUsd } from "../charts.js";
import { apiFetch } from "./api.js";
import { $, showToast } from "./dom.js";
import { appHooks, state } from "./state.js";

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
  $("csv-file-input").addEventListener("change", (e) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (files.length) previewCsvFiles(files);
  });
}
