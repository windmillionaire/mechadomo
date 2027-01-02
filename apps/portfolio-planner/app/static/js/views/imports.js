/* Statement dropzone, Quick Paste / Screenshot staging, and editable Review & Confirm staged imports. */

import { flashAutofilled, scrollIntoViewSafe } from "toolbox-ui";
import { fmtUsd } from "../../charts.js";
import { api } from "../api.js";
import {
  $,
  el,
  formatSourceTypeLabel,
  makeRobotIcon,
  setCountBadge,
  showToast,
  titleCaseLabel,
} from "../dom.js";
import { extractClipboardImage, isImageFile, parseQuickPasteRows } from "../quick_paste.js";
import { actions, state } from "../state.js";

export function wireImports() {
  const dropzone = $("statement-dropzone");
  const fileInput = $("statement-file-input");

  $("choose-file-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    fileInput.click();
  });
  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", async (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    const files = Array.from(e.dataTransfer?.files || []);
    for (const file of files) {
      await handleStatementUpload(file);
    }
  });
  dropzone.addEventListener("paste", async (e) => {
    const imgFile = extractClipboardImage(e.clipboardData);
    if (imgFile) {
      e.preventDefault();
      await handleStatementUpload(imgFile);
    }
  });
  fileInput.addEventListener("change", async () => {
    const files = Array.from(fileInput.files || []);
    fileInput.value = "";
    for (const file of files) {
      await handleStatementUpload(file);
    }
  });

  // Quick Paste Rows or Screenshot panel (screenshots route through the unified upload handler)
  const qpBox = $("quick-paste-box");
  const qpInput = $("quick-paste-input");
  const qpStageBtn = $("quick-paste-stage-btn");

  const updateQuickPastePreview = (rows) => {
    state.quickPasteRows = rows;
    const prevEl = $("quick-paste-preview");
    if (qpStageBtn) qpStageBtn.disabled = rows.length === 0;
    if (!prevEl) return;
    if (!rows.length) {
      prevEl.textContent = qpInput?.value.trim()
        ? "No valid rows found — try 'VTI 120 $34,200' or paste a table."
        : "";
      return;
    }
    const total = rows.reduce((s, r) => s + Number(r.market_value_usd || 0), 0);
    const sample = rows.slice(0, 4).map((r) => r.ticker || r.name).join(", ");
    prevEl.textContent = `Ready to stage ${rows.length} holding(s) totaling ${fmtUsd(total)} (${sample}${rows.length > 4 ? ", ..." : ""})`;
  };

  qpInput?.addEventListener("input", () => {
    updateQuickPastePreview(parseQuickPasteRows(qpInput.value, ""));
  });
  qpInput?.addEventListener("paste", async (e) => {
    const html = e.clipboardData?.getData("text/html") || "";
    const text = e.clipboardData?.getData("text/plain") || "";
    if (html && /<table\b/i.test(html)) {
      const rows = parseQuickPasteRows(text, html);
      if (rows.length > 0) {
        e.preventDefault();
        qpInput.value = rows
          .map((r) => [r.ticker || (r.is_cash ? "CASH" : ""), r.name, r.shares ?? "", r.market_value_usd ?? "", r.cost_basis_usd ?? ""].join("\t"))
          .join("\n");
        updateQuickPastePreview(rows);
        flashAutofilled(qpInput);
        return;
      }
    }
    const imgFile = extractClipboardImage(e.clipboardData);
    if (imgFile) {
      e.preventDefault();
      await handleStatementUpload(imgFile, {
        existingAccountId: $("quick-paste-account")?.value || "__new__",
        previewEl: $("quick-paste-preview"),
      });
    }
  });
  qpBox?.addEventListener("dragover", (e) => {
    e.preventDefault();
    qpBox.classList.add("dragover");
  });
  qpBox?.addEventListener("dragleave", () => qpBox.classList.remove("dragover"));
  qpBox?.addEventListener("drop", async (e) => {
    e.preventDefault();
    qpBox.classList.remove("dragover");
    const file = Array.from(e.dataTransfer?.files || []).find((f) => isImageFile(f));
    if (file) {
      await handleStatementUpload(file, {
        existingAccountId: $("quick-paste-account")?.value || "__new__",
        previewEl: $("quick-paste-preview"),
      });
    }
  });
  qpStageBtn?.addEventListener("click", async () => {
    const rows = state.quickPasteRows.length ? state.quickPasteRows : parseQuickPasteRows(qpInput?.value || "", "");
    if (!rows.length) {
      showToast("Paste at least one holding row first.", true);
      return;
    }
    const accId = $("quick-paste-account")?.value || "__new__";
    const matchedAcc = (state.overview?.accounts || []).find((a) => a.id === accId);
    qpStageBtn.disabled = true;
    try {
      await api("/api/imports/stage-rows", {
        method: "POST",
        body: {
          existing_account_id: accId,
          account_name: matchedAcc ? matchedAcc.name : "Quick Paste Import",
          institution: matchedAcc ? matchedAcc.institution : "",
          tax_bucket: matchedAcc ? matchedAcc.tax_bucket : "taxable",
          source_label: "Quick Paste",
          holdings: rows,
        },
      });
      if (qpInput) qpInput.value = "";
      updateQuickPastePreview([]);
      await refreshImports();
      showToast(`Staged ${rows.length} pasted holding(s) — review & confirm below.`, { tone: "ok" });
      const stagedCard = $("staged-imports-section")?.querySelector(".card");
      if (stagedCard) {
        scrollIntoViewSafe(stagedCard, { behavior: "smooth", block: "nearest" });
        flashAutofilled(stagedCard);
      }
    } catch (err) {
      showToast(err.message, true);
      qpStageBtn.disabled = false;
    }
  });
}

export function populateQuickPasteAccountSelector() {
  const sel = $("quick-paste-account");
  if (!sel) return;
  const prev = sel.value || "__new__";
  sel.replaceChildren(el("option", { value: "__new__", textContent: "+ New Account (Quick Paste)" }));
  for (const acc of state.overview?.accounts || []) {
    sel.append(
      el("option", {
        value: acc.id,
        textContent: `${acc.name}${acc.account_mask ? ` (${acc.account_mask})` : ""}`,
      }),
    );
  }
  if (Array.from(sel.options).some((o) => o.value === prev)) {
    sel.value = prev;
  }
}

export async function handleStatementUpload(file, { existingAccountId = "", previewEl = null } = {}) {
  if (!file) return;
  const isShot = isImageFile(file);
  const form = new FormData();
  form.append("file", file);
  form.append("delete_raw_on_commit", $("delete-raw-default")?.checked ? "true" : "false");
  if (existingAccountId) {
    form.append("existing_account_id", existingAccountId);
  }
  const chooseBtn = $("choose-file-btn");
  if (previewEl) {
    previewEl.textContent = isShot
      ? `Extracting holdings from ${file.name || "screenshot"}...`
      : `Uploading ${file.name}...`;
  }
  if (chooseBtn) {
    chooseBtn.disabled = true;
    chooseBtn.textContent = isShot ? "Extracting…" : "Uploading…";
  }
  try {
    const data = await api("/api/imports/upload", { method: "POST", body: form });
    await refreshImports();
    const imp = data.import || {};
    if (imp.status === "ready") {
      if (imp.source_type === "screenshot") {
        const count =
          data.extracted?.holdings?.length ??
          imp.parsed_payload?.accounts?.[0]?.holdings?.length ??
          0;
        if (previewEl) {
          previewEl.textContent = `Staged ${count} holding(s) from screenshot — review & confirm below.`;
        }
        showToast(`Extracted and staged ${count} holding(s) from screenshot.`, { tone: "ok" });
      } else {
        const parsedAccts = imp.parsed_payload?.accounts || [];
        const parsedCount = parsedAccts.reduce((s, a) => s + (a.holdings || []).length, 0);
        showToast(
          parsedCount > 0
            ? `Parsed ${parsedCount} holding(s) from ${file.name} — review & confirm below.`
            : `Parsed ${file.name} locally — review & confirm below.`,
          { tone: "ok" },
        );
      }
      const stagedCard = $("staged-imports-section")?.querySelector(".card");
      if (stagedCard) {
        scrollIntoViewSafe(stagedCard, { behavior: "smooth", block: "nearest" });
        if (imp.source_type === "screenshot") flashAutofilled(stagedCard);
      }
    } else if (imp.status === "pending_ai") {
      if (previewEl) {
        previewEl.textContent = `Uploaded ${file.name || "screenshot"} — run sandboxed AI extraction below.`;
      }
      showToast(`Uploaded ${file.name}. Review details & run sandboxed AI extraction below.`);
    } else if (imp.status === "error") {
      if (previewEl) previewEl.textContent = imp.error_message || "Parse failed.";
      showToast(imp.error_message || "Parse failed.", true);
    }
  } catch (err) {
    if (previewEl) previewEl.textContent = err.message;
    showToast(err.message, true);
  } finally {
    if (chooseBtn) {
      chooseBtn.disabled = false;
      chooseBtn.textContent = "Choose File(s)";
    }
  }
}

export async function refreshImports() {
  const data = await api("/api/imports");
  state.stagedImports = (data.imports || []).filter((i) => !["committed", "discarded"].includes(i.status));
  setCountBadge($("badge-imports"), state.stagedImports.length);
  renderStagedImports();
}

export function renderStagedImports() {
  const sec = $("staged-imports-section");
  sec.replaceChildren();
  if (!state.stagedImports.length) {
    sec.hidden = true;
    return;
  }
  sec.hidden = false;

  for (const imp of state.stagedImports) {
    const card = el("div", { className: "card" });
    const redactions = Object.entries(imp.pii_redactions || {})
      .map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`)
      .join(", ");

    card.append(
      el(
        "div",
        { className: "card-header" },
        el(
          "div",
          {},
          el("h3", { textContent: `Staged Import: ${imp.filename}` }),
          el(
            "div",
            { className: "row-inline", style: { marginTop: "0.25rem" } },
            el("span", { className: "pill pill-info", textContent: formatSourceTypeLabel(imp.source_type) }),
            el("span", {
              className: `pill ${imp.status === "ready" ? "pill-ok" : imp.status === "error" ? "pill-danger" : "pill-warm"}`,
              textContent: titleCaseLabel(imp.status),
            }),
            redactions
              ? el("span", { className: "pill pill-ok", textContent: `PII Scrubbed Locally: ${redactions}` })
              : null,
          ),
        ),
        el("button", {
          type: "button",
          className: "btn btn-danger-ghost btn-sm",
          textContent: "Discard & Delete File",
          onClick: async () => {
            try {
              await api(`/api/imports/${imp.id}/discard`, { method: "POST" });
              await refreshImports();
            } catch (err) {
              showToast(err.message, true);
            }
          },
        }),
      ),
    );

    if (imp.error_message) {
      card.append(el("div", { className: "callout warn" }, el("strong", { textContent: "Parser notice" }), el("span", { textContent: imp.error_message })));
    }

    if (imp.scrubbed_preview) {
      const det = el(
        "details",
        {},
        el("summary", { className: "muted", style: { cursor: "pointer", fontSize: "0.84rem" }, textContent: "Inspect PII-scrubbed text preview" }),
        el("pre", {
          style: {
            maxHeight: "180px",
            overflow: "auto",
            background: "var(--surface-2)",
            padding: "0.65rem",
            borderRadius: "8px",
            fontSize: "0.78rem",
            whiteSpace: "pre-wrap",
          },
          textContent: imp.scrubbed_preview,
        }),
      );
      card.append(det);
    }

    const payload = imp.parsed_payload || {};
    if (imp.status === "pending_ai") {
      const isScanned = Boolean(payload.is_scanned);
      let allowImgBox = null;
      const actionBar = el("div", { className: "row-inline" });
      if (isScanned) {
        allowImgBox = el("input", { type: "checkbox" });
        card.append(
          el(
            "label",
            { className: "callout warn", style: { cursor: "pointer" } },
            el(
              "span",
              { className: "row-inline" },
              allowImgBox,
              el("strong", { textContent: "Scanned PDF / Image detected — cannot scrub text locally. Approve sending raw image to sandboxed agy for vision extraction." }),
            ),
          ),
        );
      }
      const runLabel = el("span", {
        textContent: isScanned ? "Extract Image" : "Extract Scrubbed PDF",
      });
      const runBtn = el(
        "button",
        {
          type: "button",
          className: "btn btn-ai btn-sm",
          onClick: async () => {
            if (isScanned && (!allowImgBox || !allowImgBox.checked)) {
              showToast("Check the approval box first to send an image/scanned PDF to sandboxed AI.", true);
              return;
            }
            runBtn.disabled = true;
            runLabel.textContent = "Extracting...";
            try {
              await api(`/api/imports/${imp.id}/parse-with-ai?allow_raw_image=${isScanned ? "true" : "false"}`, {
                method: "POST",
              });
              await refreshImports();
            } catch (err) {
              showToast(err.message, true);
              runBtn.disabled = false;
              runLabel.textContent = "Retry Extraction";
            }
          },
        },
        makeRobotIcon(14),
        runLabel,
      );
      actionBar.append(runBtn);
      card.append(actionBar);
    }

    // Editable Review & Confirm screen for ready accounts
    const accounts = payload.accounts || [];
    if (accounts.length > 0) {
      const draftStatusEl = el("span", { className: "muted", style: { fontSize: "0.78rem" }, textContent: "" });
      const purgeChk = el("input", { type: "checkbox", checked: imp.delete_raw_on_commit });
      let saveDraftTimer = null;
      const scheduleSaveDraft = () => {
        draftStatusEl.textContent = "Saving draft...";
        window.clearTimeout(saveDraftTimer);
        saveDraftTimer = window.setTimeout(async () => {
          try {
            await api(`/api/imports/${imp.id}`, {
              method: "PATCH",
              body: {
                parsed_payload: payload,
                delete_raw_on_commit: purgeChk.checked,
              },
            });
            draftStatusEl.textContent = "Draft saved";
          } catch {
            draftStatusEl.textContent = "Draft save failed";
          }
        }, 450);
      };

      const commitBtn = el("button", {
        type: "button",
        className: "btn btn-primary",
      });

      const updateCommitBtn = () => {
        const includedCount = accounts.filter((a) => a.include_in_import !== false).length;
        commitBtn.disabled = includedCount === 0;
        commitBtn.textContent =
          includedCount === accounts.length
            ? `Confirm & Commit ${includedCount} Snapshot(s)`
            : `Confirm & Commit ${includedCount} of ${accounts.length} Account(s)`;
      };
      updateCommitBtn();

      if (payload.reconciliation_notes) {
        card.append(el("p", { className: "muted", style: { fontSize: "0.85rem" }, textContent: payload.reconciliation_notes }));
      }
      const existingAccounts = state.overview?.accounts || [];
      accounts.forEach((acct) => {
        if (acct.include_in_import === undefined) acct.include_in_import = true;
        const included = acct.include_in_import !== false;

        // Pre-match to an existing account by mask or name unless user explicitly picked one
        if (acct.existing_account_id === undefined) {
          const inMask = (acct.account_mask || "").trim();
          const inName = (acct.account_name || "").trim().toLowerCase();
          const matched = existingAccounts.find(
            (ea) =>
              (inMask && ea.account_mask && ea.account_mask === inMask) ||
              (inName && ea.name.trim().toLowerCase() === inName),
          );
          acct.existing_account_id = matched ? matched.id : "__new__";
        }

        const acctBox = el("div", {
          className: "staged-import-acct",
          style: {
            opacity: included ? "1" : "0.55",
          },
        });

        const includeLabelEl = el("strong", { textContent: included ? "Include in import" : "Skipped (will not be imported)" });
        const includeChk = el("input", { type: "checkbox", checked: included });
        includeChk.addEventListener("change", () => {
          acct.include_in_import = includeChk.checked;
          acctBox.style.opacity = includeChk.checked ? "1" : "0.55";
          includeLabelEl.textContent = includeChk.checked ? "Include in import" : "Skipped (will not be imported)";
          updateCommitBtn();
          scheduleSaveDraft();
        });

        const autoChk = el("input", { type: "checkbox", checked: Boolean(acct.is_auto_rebalancing) });
        autoChk.addEventListener("change", () => {
          acct.is_auto_rebalancing = autoChk.checked;
          scheduleSaveDraft();
        });

        const targetSel = el("select", {}, el("option", { value: "__new__", textContent: "+ Create new account" }));
        for (const ea of existingAccounts) {
          targetSel.append(
            el("option", {
              value: ea.id,
              textContent: `${ea.name}${ea.account_mask ? ` (${ea.account_mask})` : ""}`,
            }),
          );
        }
        targetSel.value = acct.existing_account_id || "__new__";
        targetSel.addEventListener("change", () => {
          acct.existing_account_id = targetSel.value;
          scheduleSaveDraft();
        });

        const nameIn = el("input", { type: "text", value: acct.account_name || "" });
        nameIn.addEventListener("input", () => {
          acct.account_name = nameIn.value;
          scheduleSaveDraft();
        });
        const dateIn = el("input", { type: "date", value: (acct.as_of_date || "").slice(0, 10) });
        dateIn.addEventListener("change", () => {
          acct.as_of_date = dateIn.value;
          scheduleSaveDraft();
        });
        const tbSel = el(
          "select",
          {},
          el("option", { value: "taxable", textContent: "Taxable" }),
          el("option", { value: "tax_deferred", textContent: "Tax-Deferred" }),
          el("option", { value: "tax_free", textContent: "Tax-Free" }),
        );
        tbSel.value = acct.tax_bucket || "taxable";
        tbSel.addEventListener("change", () => {
          acct.tax_bucket = tbSel.value;
          scheduleSaveDraft();
        });

        const reconcilePillEl = el("span", { className: "pill num" });
        const updateReconcileBadge = () => {
          const computed = (acct.holdings || []).reduce((s, h) => s + Number(h.market_value_usd || 0), 0);
          const reported =
            acct.reported_total_usd !== null && acct.reported_total_usd !== undefined
              ? Number(acct.reported_total_usd)
              : computed;
          const diff = computed - reported;
          const reconciled = Math.abs(diff) <= Math.max(1, Math.abs(reported) * 0.002);
          reconcilePillEl.className = `pill num ${reconciled ? "pill-ok" : "pill-warm"}`;
          reconcilePillEl.textContent = reconciled
            ? `Matches Total: ${fmtUsd(computed)}`
            : `Sum ${fmtUsd(computed)} vs. Reported ${fmtUsd(reported)} (${fmtUsd(diff, true)})`;
        };
        updateReconcileBadge();

        acctBox.append(
          el(
            "div",
            { className: "row-between" },
            el(
              "label",
              { className: "row-inline", style: { cursor: "pointer", fontSize: "0.88rem" } },
              includeChk,
              includeLabelEl,
              acct.account_mask ? el("span", { className: "pill num", textContent: acct.account_mask }) : null,
            ),
            el(
              "label",
              { className: "row-inline", style: { cursor: "pointer", fontSize: "0.84rem" } },
              autoChk,
              "Auto-rebalancing (exclude from manual trades)",
            ),
          ),
          el(
            "div",
            { className: "form-grid" },
            el("div", { className: "field" }, el("label", { textContent: "Assign to Account" }), targetSel),
            el("div", { className: "field" }, el("label", { textContent: "Account Name" }), nameIn),
            el("div", { className: "field" }, el("label", { textContent: "Tax Bucket" }), tbSel),
            el("div", { className: "field" }, el("label", { textContent: "As-Of Date" }), dateIn),
            el("div", { className: "field" }, el("label", { textContent: "Reconciliation Check" }), reconcilePillEl),
          ),
        );

        const tbody = el("tbody");
        (acct.holdings || []).forEach((h) => {
          const tickerIn = el("input", {
            type: "text",
            value: h.ticker || "",
            placeholder: h.is_cash ? "CASH" : "Ticker",
            style: { maxWidth: "105px" },
          });
          tickerIn.addEventListener("input", () => {
            h.ticker = tickerIn.value.trim().toUpperCase();
            scheduleSaveDraft();
          });

          const secNameIn = el("input", {
            type: "text",
            value: h.name || "",
            placeholder: "Security name",
            style: { minWidth: "160px" },
          });
          secNameIn.addEventListener("input", () => {
            h.name = secNameIn.value;
            scheduleSaveDraft();
          });

          const sharesIn = el("input", {
            type: "number",
            step: "any",
            value: h.shares ?? "",
            placeholder: "—",
            style: { maxWidth: "100px" },
          });
          sharesIn.addEventListener("input", () => {
            h.shares = sharesIn.value === "" ? null : parseFloat(sharesIn.value);
            scheduleSaveDraft();
          });

          const mvIn = el("input", {
            type: "number",
            step: "0.01",
            value: h.market_value_usd ?? 0,
            style: { maxWidth: "120px" },
          });
          mvIn.addEventListener("input", () => {
            h.market_value_usd = parseFloat(mvIn.value) || 0;
            updateReconcileBadge();
            scheduleSaveDraft();
          });

          const basisIn = el("input", {
            type: "number",
            step: "0.01",
            value: h.cost_basis_usd ?? "",
            placeholder: "—",
            style: { maxWidth: "110px" },
          });
          basisIn.addEventListener("input", () => {
            h.cost_basis_usd = basisIn.value === "" ? null : parseFloat(basisIn.value);
            scheduleSaveDraft();
          });

          const cashChk = el("input", { type: "checkbox", checked: Boolean(h.is_cash), "aria-label": "Cash or money market" });
          cashChk.addEventListener("change", () => {
            h.is_cash = cashChk.checked;
            tickerIn.placeholder = h.is_cash ? "CASH" : "Ticker";
            scheduleSaveDraft();
          });

          const tr = el(
            "tr",
            {},
            el("td", {}, tickerIn),
            el("td", {}, secNameIn),
            el("td", {}, sharesIn),
            el("td", {}, mvIn),
            el("td", {}, basisIn),
            el("td", { style: { textAlign: "center" } }, cashChk),
            el(
              "td",
              { className: "actions-cell" },
              el("button", {
                type: "button",
                className: "btn btn-ghost btn-sm text-danger",
                textContent: "Remove",
                onClick: () => {
                  const curIdx = acct.holdings.indexOf(h);
                  if (curIdx !== -1) acct.holdings.splice(curIdx, 1);
                  tr.remove();
                  updateReconcileBadge();
                  scheduleSaveDraft();
                },
              }),
            ),
          );
          tbody.append(tr);
        });

        acctBox.append(
          el(
            "div",
            { className: "table-wrapper", tabIndex: 0, role: "region", "aria-label": `Extracted holdings for ${acct.account_name}` },
            el(
              "table",
              {},
              el(
                "thead",
                {},
                el(
                  "tr",
                  {},
                  el("th", { textContent: "Ticker" }),
                  el("th", { textContent: "Security" }),
                  el("th", { textContent: "Shares" }),
                  el("th", { textContent: "Market Value ($)" }),
                  el("th", { textContent: "Cost Basis ($)" }),
                  el("th", { textContent: "Cash?" }),
                  el("th", { textContent: "" }),
                ),
              ),
              tbody,
            ),
          ),
        );
        card.append(acctBox);
      });

      purgeChk.addEventListener("change", () => scheduleSaveDraft());

      commitBtn.addEventListener("click", async () => {
        window.clearTimeout(saveDraftTimer);
        commitBtn.disabled = true;
        try {
          const res = await api(`/api/imports/${imp.id}/commit`, {
            method: "POST",
            body: {
              parsed_payload: payload,
              delete_raw_on_commit: purgeChk.checked,
            },
          });
          await Promise.all([refreshImports(), actions.refreshOverview()]);
          showToast(
            `Committed ${res.snapshots.length} snapshot(s)${res.raw_file_purged ? " and purged raw statement file." : "."}`,
            { tone: "ok" },
          );
        } catch (err) {
          showToast(err.message, true);
          updateCommitBtn();
        }
      });

      card.append(
        el(
          "div",
          { className: "row-between" },
          el(
            "div",
            { className: "row-inline" },
            el("label", { className: "row-inline", style: { cursor: "pointer", fontSize: "0.86rem" } }, purgeChk, "Purge raw statement file on commit"),
            draftStatusEl,
          ),
          commitBtn,
        ),
      );
    }

    sec.append(card);
  }
}
