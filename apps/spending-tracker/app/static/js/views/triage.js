import { closeActionMenu, createCardActions, disableAutofill, preserveViewportState } from "toolbox-ui";
import { fmtExactUsd, fmtUsd } from "../../charts.js";
import { api, buildOverviewParams } from "../api.js";
import { $, confirmAction, showToast } from "../dom.js";
import { buildCategoryPickerOptions, createCategoryPicker } from "../picker.js";
import { actions, state } from "../state.js";

// ── Quick Triage & Duplicate Screening ────────────────────────────────────────

let _dupScanPollTimer = null;
let _dupScanPollCount = 0;
const MAX_DUP_SCAN_POLLS = 6;

export function clearDupScanPoll({ resetCount = false } = {}) {
  if (_dupScanPollTimer !== null) {
    clearTimeout(_dupScanPollTimer);
    _dupScanPollTimer = null;
  }
  if (resetCount) _dupScanPollCount = 0;
}

export function updateDupScanNote(triage) {
  const noteEl = $("triage-dup-scan-note");
  if (!noteEl) return;
  const scanning = Boolean(triage?.duplicates_scanning);
  const pending = Number(triage?.duplicates_pending_review || 0);
  if (!triage || (!scanning && pending <= 0)) {
    noteEl.hidden = true;
    noteEl.textContent = "";
    return;
  }
  if (scanning) {
    noteEl.textContent =
      pending > 0
        ? `Running AI duplicate check on ${pending} pair${pending === 1 ? "" : "s"}…`
        : "Running AI duplicate check…";
  } else {
    noteEl.textContent = `${pending} duplicate candidate${pending === 1 ? "" : "s"} awaiting review — click Re-screen Duplicates.`;
  }
  noteEl.hidden = false;
}

export function scheduleDupScanPoll() {
  if (!state.user || $("app-shell")?.hidden) return;
  if (_dupScanPollCount >= MAX_DUP_SCAN_POLLS) return;
  if (_dupScanPollTimer !== null) return;
  _dupScanPollCount += 1;
  _dupScanPollTimer = setTimeout(async () => {
    _dupScanPollTimer = null;
    if (!state.user || $("app-shell")?.hidden) return;
    try {
      const ov = await api(`/api/overview?${buildOverviewParams().toString()}`);
      if (!state.user || $("app-shell")?.hidden) return;
      const prevDupIds = JSON.stringify((state.overview?.triage?.duplicates || []).map((d) => d.id));
      state.overview = ov;
      state.accounts = ov.accounts || [];
      state.archivedAccounts = ov.archived_accounts || [];
      state.categories = ov.categories_master || [];
      state.swarmSuggestions = ov.ai_suggestions || [];
      const nextDupIds = JSON.stringify((ov?.triage?.duplicates || []).map((d) => d.id));
      const editingTriageInput = Boolean(
        document.activeElement && $("triage-list")?.contains(document.activeElement),
      );
      if (editingTriageInput && prevDupIds === nextDupIds) {
        updateDupScanNote(ov?.triage);
        if (ov?.triage?.duplicates_scanning) {
          scheduleDupScanPoll();
        } else {
          clearDupScanPoll({ resetCount: true });
        }
        return;
      }
      renderTriageCard();
    } catch {
      // Quietly ignore transient background poll failures
    }
  }, 2500);
}

export function renderTriageCard() {
  closeActionMenu();
  preserveViewportState($("workspace-main"), _renderTriageCardBody, { focusContainer: $("triage-card") });
}

function _renderTriageCardBody() {
  const triage = state.overview?.triage;
  const card = $("triage-card");
  const aiHeaderBtn = $("tx-ai-categorize-btn");
  const rescreenBtn = $("rescreen-duplicates-btn");
  const isScanning = Boolean(triage?.duplicates_scanning);
  const pendingDup = Number(triage?.duplicates_pending_review || 0);
  clearDupScanPoll({ resetCount: !isScanning });
  updateDupScanNote(triage);

  if (!triage || (triage.total_count === 0 && pendingDup === 0 && !isScanning)) {
    card.hidden = true;
    aiHeaderBtn.hidden = true;
    return;
  }
  card.hidden = false;
  const uncatCnt = triage.uncategorized_total_count || 0;
  const opCnt = triage.opaque_pending_count || 0;
  const dupItems = triage.duplicates || [];
  const dupCnt = dupItems.length;
  aiHeaderBtn.hidden = uncatCnt === 0;
  $("run-ai-categorize-btn").hidden = uncatCnt === 0;
  $("dismiss-opaque-btn").hidden = opCnt === 0;
  if (rescreenBtn && rescreenBtn.dataset.loading !== "true") {
    rescreenBtn.disabled = isScanning;
  }

  const summaryParts = [];
  if (uncatCnt > 0 || (opCnt === 0 && dupCnt === 0 && pendingDup === 0 && !isScanning)) {
    summaryParts.push(`${uncatCnt} Uncategorized`);
  }
  if (opCnt > 0) summaryParts.push(`${opCnt} Opaque ≥ ${fmtUsd(triage.opaque_threshold_usd)}`);
  if (dupCnt > 0) summaryParts.push(`${dupCnt} Duplicate${dupCnt === 1 ? "" : "s"}`);
  if (pendingDup > 0 && dupCnt === 0) {
    summaryParts.push(`${pendingDup} Pending Check`);
  } else if (isScanning && summaryParts.length === 0) {
    summaryParts.push("Checking Duplicates");
  }
  $("triage-summary-pill").textContent = summaryParts.join(" · ");
  $("triage-body").hidden = !state.triageExpanded;
  $("toggle-triage-body-btn").textContent = state.triageExpanded ? "Collapse" : "Expand";
  $("toggle-triage-body-btn").setAttribute("aria-expanded", String(state.triageExpanded));

  // S4: Manual-vs-CSV collisions & duplicate-charge alerts
  const dupSection = $("triage-duplicates-section");
  const dupList = $("triage-duplicates-list");
  if (dupSection && dupList) {
    dupList.replaceChildren();
    dupSection.hidden = dupCnt === 0;
    for (const dup of dupItems) {
      const row = document.createElement("div");
      row.className = "triage-dup-row";

      const info = document.createElement("div");
      info.className = "triage-dup-info";

      const head = document.createElement("div");
      head.className = "row-inline";
      const titleEl = document.createElement("strong");
      titleEl.textContent = dup.merchant_name || "Duplicate candidate";
      const badge = document.createElement("span");
      badge.className = `pill ${dup.kind === "manual_vs_csv" ? "pill-warm" : "pill-danger"}`;
      badge.textContent = dup.kind === "manual_vs_csv" ? "Manual vs CSV" : "Double Charge";
      const amtBadge = document.createElement("span");
      amtBadge.className = "num strong";
      amtBadge.textContent = fmtExactUsd(dup.amount_usd);
      head.append(titleEl, badge, amtBadge);

      const pairBox = document.createElement("div");
      pairBox.className = "triage-dup-pair";
      const addSide = (tagText, txObj) => {
        if (!txObj) return;
        const side = document.createElement("div");
        side.className = "triage-dup-side";
        const tg = document.createElement("span");
        tg.className = "triage-dup-tag";
        tg.textContent = tagText;
        const det = document.createElement("span");
        det.className = "tx-raw";
        const memoSuffix = txObj.memo ? ` · Memo: "${txObj.memo}"` : "";
        det.textContent = `${txObj.tx_date} · ${txObj.account_name || ""} · ${txObj.raw_description || txObj.merchant_name}${memoSuffix}`;
        side.append(tg, det);
        pairBox.append(side);
      };

      if (dup.kind === "manual_vs_csv") {
        addSide("Manual", dup.manual_tx);
        addSide("Imported", dup.imported_tx);
      } else {
        addSide("Charge 1", dup.first_tx);
        addSide("Charge 2", dup.second_tx);
      }
      info.append(head, pairBox);
      if (dup.ai_reason) {
        const aiNote = document.createElement("div");
        aiNote.className = "triage-dup-reason";
        aiNote.textContent = `AI: ${dup.ai_reason}`;
        info.append(aiNote);
      }

      const dupBody = document.createElement("div");
      dupBody.className = "triage-dup-body";
      dupBody.append(info);

      /** @type {import("toolbox-ui").CardPrimaryAction[]} */
      const dupPrimary = [];

      if (dup.kind === "manual_vs_csv" && dup.manual_tx && dup.imported_tx) {
        dupPrimary.push({
          label: "Merge & Remove Dupe",
          icon: "check",
          variant: "primary",
          title: "Merge manual memo into imported row and remove manual duplicate",
          onClick: async () => {
            const mTx = dup.manual_tx;
            const iTx = dup.imported_tx;
            const prevImported = {
              memo: iTx.memo || "",
              category_id: iTx.category_id || null,
              is_one_off: Boolean(iTx.is_one_off),
              triage_reviewed: Boolean(iTx.triage_reviewed),
            };
            const mMemo = (mTx.memo || "").trim();
            const iMemo = (iTx.memo || "").trim();
            let mergedMemo = iMemo;
            if (mMemo && !iMemo.toLowerCase().includes(mMemo.toLowerCase())) {
              mergedMemo = iMemo ? `${iMemo} · ${mMemo}` : mMemo;
            }
            const patch = {
              memo: mergedMemo,
              triage_reviewed: true,
            };
            if (!iTx.category_id && mTx.category_id) patch.category_id = mTx.category_id;
            if (mTx.is_one_off && !iTx.is_one_off) patch.is_one_off = true;
            try {
              await api(`/api/transactions/${iTx.id}`, { method: "PATCH", body: patch });
              await api(`/api/transactions/${mTx.id}`, { method: "DELETE" });
              await actions.refreshAll({ preserveTxScroll: true });
              showToast("Merged note into imported row and removed manual duplicate.", {
                tone: "ok",
                onUndo: async () => {
                  await api(`/api/transactions/${iTx.id}`, { method: "PATCH", body: prevImported });
                  await api("/api/transactions", {
                    method: "POST",
                    body: {
                      account_id: mTx.account_id,
                      tx_date: mTx.tx_date,
                      merchant_name: mTx.merchant_name,
                      raw_description: mTx.raw_description || mTx.merchant_name,
                      amount_usd: mTx.amount_usd,
                      flow_kind: mTx.flow_kind || "expense",
                      entity_scope: mTx.entity_scope || "personal",
                      category_id: mTx.category_id || null,
                      is_one_off: Boolean(mTx.is_one_off),
                      memo: mTx.memo || "",
                    },
                  });
                  await actions.refreshAll({ preserveTxScroll: true });
                  showToast("Restored manual transaction.");
                },
              });
            } catch (err) {
              showToast(err.message, { tone: "danger" });
            }
          },
        });
      } else if (dup.kind === "double_charge" && dup.second_tx) {
        dupPrimary.push({
          label: "Remove Duplicate",
          icon: "trash",
          variant: "danger",
          onClick: async () => {
            const ok = await confirmAction({
              title: "Remove duplicate charge?",
              body: `Delete the second charge for ${dup.merchant_name} (${fmtExactUsd(dup.second_tx.amount_usd)} on ${dup.second_tx.tx_date})?`,
              confirmLabel: "Delete Duplicate",
              danger: true,
            });
            if (!ok) return;
            try {
              await api(`/api/transactions/${dup.second_tx.id}`, { method: "DELETE" });
              await actions.refreshAll({ preserveTxScroll: true });
              showToast("Removed duplicate transaction.", { tone: "ok" });
            } catch (err) {
              showToast(err.message, { tone: "danger" });
            }
          },
        });
      }

      dupPrimary.push({
        label: "Dismiss",
        icon: "close",
        onClick: async () => {
          try {
            await api("/api/triage/dismiss", {
              method: "POST",
              body: { tx_ids: dup.tx_ids, pair_key: dup.id, kind: dup.kind },
            });
            await actions.refreshAll({ preserveTxScroll: true });
            showToast("Dismissed duplicate alert.");
          } catch (err) {
            showToast(err.message, { tone: "danger" });
          }
        },
      });

      const dupActions = createCardActions({
        ariaLabel: `Actions for ${dup.merchant_name || "duplicate candidate"}`,
        primary: dupPrimary,
      });

      row.append(dupBody, dupActions);
      dupList.append(row);
    }
  }

  const list = $("triage-list");
  list.replaceChildren();
  const allTriageItems = triage.items || [];
  const visibleTriageItems = allTriageItems.slice(0, state.triageVisibleCount);
  for (const tx of visibleTriageItems) {
    const txSplits = Array.isArray(tx.splits) ? tx.splits : [];
    const isSplit = Boolean(tx.is_split && txSplits.length >= 2);

    const row = document.createElement("div");
    row.className = isSplit ? "triage-row triage-row-split" : "triage-row";

    const info = document.createElement("div");
    const top = document.createElement("div");
    top.className = "row-inline";
    const strong = document.createElement("strong");
    strong.textContent = tx.merchant_name || tx.raw_description;
    top.append(strong);
    if (isSplit) {
      const splitBadge = document.createElement("span");
      splitBadge.className = "pill pill-accent";
      splitBadge.textContent = `Split · ${txSplits.length}`;
      top.append(splitBadge);
    }
    const reason = document.createElement("span");
    reason.className = "pill pill-warm";
    reason.textContent = tx.triage_reason === "opaque_large" ? "Opaque" : "Uncategorized";
    top.append(reason);
    const sub = document.createElement("div");
    sub.className = "tx-raw";
    sub.textContent = `${tx.tx_date} · ${tx.account_name} · ${tx.raw_description}`;
    info.append(top, sub);

    const amt = document.createElement("div");
    amt.className = "num strong";
    amt.textContent = fmtExactUsd(tx.amount_usd);

    if (isSplit) {
      const uncatLegs = txSplits.filter((s) => {
        const fk = s.flow_kind || "expense";
        return (fk === "expense" || fk === "refund") && !s.category_id;
      }).length;
      const splitNote = document.createElement("div");
      splitNote.className = "triage-split-note";
      splitNote.textContent = uncatLegs > 0
        ? `${uncatLegs} uncategorized split leg${uncatLegs === 1 ? "" : "s"} — categorize in Split modal`
        : `Split across ${txSplits.length} allocation lines`;

      const rowBody = document.createElement("div");
      rowBody.className = "triage-row-body";
      rowBody.append(info, amt, splitNote);

      /** @type {import("toolbox-ui").CardPrimaryAction[]} */
      const splitPrimary = [
        {
          label: "Edit Split",
          icon: "edit",
          variant: "primary",
          onClick: () => actions.openSplitDialog(tx),
        },
      ];

      if (uncatLegs === 0) {
        splitPrimary.push({
          label: "Dismiss",
          icon: "close",
          title: "Mark reviewed",
          onClick: async () => {
            try {
              await api("/api/triage/dismiss", { method: "POST", body: { tx_ids: [tx.id] } });
              await actions.refreshAll();
              showToast("Marked item reviewed.", {
                onUndo: async () => {
                  await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { triage_reviewed: false } });
                  await actions.refreshAll();
                },
              });
            } catch (err) {
              showToast(err.message, { tone: "danger" });
            }
          },
        });
      }

      row.append(
        rowBody,
        createCardActions({
          ariaLabel: `Actions for ${tx.merchant_name || tx.raw_description}`,
          primary: splitPrimary,
        }),
      );
      list.append(row);
      continue;
    }

    const catPicker = createCategoryPicker({
      options: buildCategoryPickerOptions(tx.entity_scope, { valueKey: "id", includeBlank: true }),
      value: tx.category_id || "",
      ariaLabel: `Category for ${tx.merchant_name}`,
    });

    const memoIn = disableAutofill(document.createElement("input"));
    memoIn.className = "tx-memo-input";
    memoIn.value = tx.memo || "";
    memoIn.placeholder = tx.is_opaque ? "Add note…" : "Optional memo…";
    memoIn.setAttribute("aria-label", `Memo for ${tx.merchant_name}`);

    const doSave = async () => {
      try {
        const prevSnap = {
          category_id: tx.category_id || null,
          memo: tx.memo || "",
          triage_reviewed: Boolean(tx.triage_reviewed),
        };
        await api(`/api/transactions/${tx.id}`, {
          method: "PATCH",
          body: {
            category_id: catPicker.getValue() || null,
            memo: memoIn.value,
            triage_reviewed: true,
          },
        });
        await actions.refreshAll();
        showToast("Saved triage item.", {
          tone: "ok",
          onUndo: async () => {
            await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: prevSnap });
            await actions.refreshAll();
            showToast("Reverted triage edit.");
          },
        });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    };
    memoIn.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        doSave();
      }
    });

    const rowBody = document.createElement("div");
    rowBody.className = "triage-row-body";
    rowBody.append(info, amt, catPicker, memoIn);

    /** @type {import("toolbox-ui").CardPrimaryAction[]} */
    const triagePrimary = [
      {
        label: "Save",
        icon: "check",
        variant: "primary",
        onClick: doSave,
      },
      {
        label: "Rule",
        icon: "plus",
        title: "Save category and create a reusable merchant rule",
        onClick: async () => {
          try {
            const res = await api(`/api/transactions/${tx.id}`, {
              method: "PATCH",
              body: {
                category_id: catPicker.getValue() || null,
                memo: memoIn.value,
                triage_reviewed: true,
                save_as_rule: true,
              },
            });
            showToast(`Saved rule (updated ${res.reapplied_count || 0} matching rows).`, { tone: "ok" });
            await actions.refreshAll();
          } catch (err) {
            showToast(err.message, { tone: "danger" });
          }
        },
      },
      {
        label: "Dismiss",
        icon: "close",
        title: "Mark reviewed",
        onClick: async () => {
          try {
            await api("/api/triage/dismiss", { method: "POST", body: { tx_ids: [tx.id] } });
            await actions.refreshAll();
            showToast("Marked item reviewed.", {
              onUndo: async () => {
                await api(`/api/transactions/${tx.id}`, { method: "PATCH", body: { triage_reviewed: false } });
                await actions.refreshAll();
              },
            });
          } catch (err) {
            showToast(err.message, { tone: "danger" });
          }
        },
      },
    ];

    row.append(
      rowBody,
      createCardActions({
        ariaLabel: `Actions for ${tx.merchant_name || tx.raw_description}`,
        primary: triagePrimary,
      }),
    );
    list.append(row);
  }

  const triagePager = $("triage-load-more-bar");
  if (triagePager) {
    const remaining = Math.max(0, allTriageItems.length - visibleTriageItems.length);
    triagePager.hidden = remaining === 0;
    if (remaining > 0) {
      const totalLabel = triage.total_count > allTriageItems.length
        ? `${visibleTriageItems.length} of ${triage.total_count} items shown`
        : `${visibleTriageItems.length} of ${allTriageItems.length} items shown`;
      $("triage-load-more-info").textContent = totalLabel;
      $("triage-load-more-btn").textContent = `Load ${Math.min(40, remaining)} more`;
    }
  }

  if (isScanning) {
    scheduleDupScanPoll();
  }
}

export async function runRescreenDuplicates() {
  const btn = $("rescreen-duplicates-btn");
  if (btn?.dataset.loading === "true") return;
  if (btn) {
    btn.dataset.loading = "true";
    btn.disabled = true;
    btn.setAttribute("aria-busy", "true");
  }
  try {
    const res = await api("/api/triage/screen-duplicates", { method: "POST" });
    await actions.refreshAll({ preserveTxScroll: true });
    const reviewed = Number(res?.reviewed || 0);
    const likely = Number(res?.likely_duplicates || 0);
    if (reviewed > 0) {
      showToast(
        `Screened ${reviewed} pair${reviewed === 1 ? "" : "s"} (${likely} likely duplicate${likely === 1 ? "" : "s"} found).`,
        { tone: likely > 0 ? "warm" : "ok" },
      );
    } else if (likely > 0) {
      showToast(`${likely} likely duplicate${likely === 1 ? "" : "s"} ready in triage.`, { tone: "ok" });
    } else {
      showToast("No unreviewed duplicate candidates found.", { tone: "ok" });
    }
  } catch (err) {
    showToast(err.message || "Duplicate screening failed.", { tone: "danger" });
  } finally {
    if (btn) {
      btn.dataset.loading = "false";
      btn.disabled = Boolean(state.overview?.triage?.duplicates_scanning);
      btn.removeAttribute("aria-busy");
    }
  }
}

export function wireTriageEvents() {
  $("toggle-triage-body-btn").addEventListener("click", () => {
    state.triageExpanded = !state.triageExpanded;
    renderTriageCard();
  });
  $("triage-load-more-btn").addEventListener("click", () => {
    state.triageVisibleCount += 40;
    renderTriageCard();
  });
  $("dismiss-opaque-btn").addEventListener("click", async () => {
    const res = await api("/api/triage/dismiss", { method: "POST", body: { tx_ids: [] } });
    showToast(`Dismissed ${res.dismissed_count} opaque items.`);
    await actions.refreshAll();
  });
  $("rescreen-duplicates-btn")?.addEventListener("click", runRescreenDuplicates);
  $("run-ai-categorize-btn").addEventListener("click", () => actions.launchInlineCategorizer({ autoStart: false }));
}
