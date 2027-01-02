/* Giving Planner — Grants, DAF Contributions, Checkpoints Ledger, Interactive Grant Docket & Tax Sheet */

import {
  createCardActions,
  createOverflowButton,
  getEffectiveTimezone,
  preserveViewportState,
  printSection,
  tbIcon,
  wireCopyButtons,
} from "toolbox-ui";
import { fmtExactUsd, fmtUsd } from "../../charts.js";
import { apiFetch } from "../api.js";
import {
  $,
  applyNoAutofill,
  confirmAction,
  formatSettlementLag,
  scheduleUndoableDelete,
  showToast,
  verdictLabel,
} from "../dom.js";
import { createOrgLink } from "../routing.js";
import { appHooks, state } from "../state.js";

let _copyCtrl = null;

function _localTodayIso() {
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

function _channelDisplayLabel(ch) {
  return { all: "All channels", daf: "DAF only", direct: "Direct only", employer_match: "Employer match" }[ch] || ch;
}

function _getFilteredGrants() {
  const q = state.ledgerSearch.trim().toLowerCase();
  return state.grants.filter((g) => {
    if (!q) return true;
    return `${g.org_name} ${g.cause_name || ""} ${g.designation || ""} ${g.memo || ""} ${g.grant_date} ${g.paid_date || ""} ${g.is_recurring ? "recurring" : ""}`
      .toLowerCase()
      .includes(q);
  });
}

function _getFilteredContributions() {
  const q = state.ledgerSearch.trim().toLowerCase();
  return state.contributions.filter((c) => {
    if (!q) return true;
    return `${c.symbol || ""} ${c.asset_description || ""} ${c.contrib_date} ${c.memo || ""}`
      .toLowerCase()
      .includes(q);
  });
}

export function renderLedgerScopeNote(grantsCount = null, contribsCount = null) {
  const note = $("ledger-scope-note");
  const ov = state.overview;
  if (!note) return;
  const sub = state.ledgerSubview;
  if (!ov || (sub !== "grants" && sub !== "contributions")) {
    note.hidden = true;
    return;
  }
  const gCount = grantsCount === null ? _getFilteredGrants().length : grantsCount;
  const cCount = contribsCount === null ? _getFilteredContributions().length : contribsCount;
  note.hidden = false;
  const winStr = ov.date_from && ov.date_to ? `${ov.timeframe_label} (${ov.date_from} to ${ov.date_to})` : ov.timeframe_label;
  if (sub === "grants") {
    note.textContent = `Showing ${winStr} · ${_channelDisplayLabel(state.channel)} · ${gCount} grant${gCount === 1 ? "" : "s"}`;
  } else {
    note.textContent = `Showing ${winStr} · ${cCount} DAF contribution${cCount === 1 ? "" : "s"}`;
  }
}

/**
 * @param {any} contrib
 * @param {{ onSaved?: ((updated: any) => Promise<void> | void) | null }} [opts]
 */
function _makeInlineBasisInput(contrib, { onSaved = null } = {}) {
  const bIn = applyNoAutofill(document.createElement("input"));
  bIn.type = "number";
  bIn.min = "0";
  bIn.step = "0.01";
  bIn.placeholder = "Basis $";
  bIn.className = "inline-basis num";
  if (contrib.cost_basis_usd !== null && contrib.cost_basis_usd !== undefined) {
    bIn.value = String(contrib.cost_basis_usd);
  }
  bIn.setAttribute("aria-label", `Original cost basis in dollars for ${contrib.symbol || "contribution"}`);
  let saving = false;
  const commit = async () => {
    if (saving) return;
    const raw = bIn.value.trim();
    if (raw === "") return;
    const parsed = Number(raw);
    if (Number.isNaN(parsed) || parsed < 0) {
      showToast({ message: "Enter a non-negative dollar cost basis.", tone: "danger" });
      return;
    }
    saving = true;
    bIn.disabled = true;
    try {
      const updated = await apiFetch(`/api/contributions/${contrib.id}`, {
        method: "PATCH",
        body: { cost_basis_usd: parsed },
      });
      state.editingTaxBasisIds.delete(contrib.id);
      if (typeof onSaved === "function") await onSaved(updated);
      else await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
      bIn.disabled = false;
      saving = false;
    }
  };
  bIn.addEventListener("change", commit);
  bIn.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      commit();
    }
  });
  return bIn;
}

function _renderLedgerTablesInner() {
  // Grants Ledger (scoped to topbar timeframe & channel)
  const gBody = $("grants-tbody");
  gBody.replaceChildren();
  const filteredGrants = _getFilteredGrants();

  if (!filteredGrants.length) {
    const tr = document.createElement("tr");
    const tdEmpty = document.createElement("td");
    tdEmpty.colSpan = 6;
    tdEmpty.className = "muted";
    const ov = state.overview;
    tdEmpty.textContent = ov
      ? `No grants in ${ov.timeframe_label} (${_channelDisplayLabel(state.channel)}). Adjust filters or add a grant.`
      : "No grants recorded yet. Import a CSV or add a grant above.";
    tr.append(tdEmpty);
    gBody.append(tr);
  } else {
    for (const g of filteredGrants.slice(0, 250)) {
      const tr = document.createElement("tr");
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "tnum";
      const grantDtSpan = document.createElement("div");
      grantDtSpan.textContent = g.grant_date;
      th.append(grantDtSpan);
      const lag = formatSettlementLag(g.grant_date, g.paid_date);
      if (lag) {
        const paidMeta = document.createElement("div");
        paidMeta.className = "grant-paid-meta";
        paidMeta.title = lag.titleText;
        const paidTxt = document.createElement("span");
        paidTxt.textContent = `Paid ${lag.paidDate}`;
        const lagBadge = document.createElement("span");
        lagBadge.className = `tb-badge num${lag.isSlow ? " tb-badge-warm" : ""}`;
        lagBadge.textContent = lag.badgeText;
        paidMeta.append(paidTxt, lagBadge);
        th.append(paidMeta);
      }

      const tdOrg = document.createElement("td");
      tdOrg.dataset.label = "Organization";
      const orgStack = document.createElement("div");
      orgStack.className = "cell-stack";
      orgStack.append(createOrgLink(g.org_id, g.org_name));
      if (g.designation || g.memo) {
        const m = document.createElement("div");
        m.className = "meta-inline";
        m.textContent = [g.designation, g.memo].filter(Boolean).join(" · ");
        orgStack.append(m);
      }
      tdOrg.append(orgStack);

      const tdCause = document.createElement("td");
      tdCause.dataset.label = "Cause";
      tdCause.textContent = g.cause_name || "Unassigned";

      const tdCh = document.createElement("td");
      tdCh.dataset.label = "Channel";
      const chLbl = { daf: "DAF", direct: "Direct", employer_match: "Match" }[g.channel] || g.channel;
      const stLbl = g.status ? g.status.charAt(0).toUpperCase() + g.status.slice(1) : "Approved";
      const chWrap = document.createElement("div");
      chWrap.className = "grant-status-wrap";
      const chBadge = document.createElement("span");
      chBadge.className = "badge";
      chBadge.textContent = chLbl || "";
      const stSpan = document.createElement("span");
      stSpan.className = "meta-inline";
      stSpan.style.marginTop = "0";
      stSpan.textContent = stLbl;
      chWrap.append(chBadge, stSpan);
      if (g.is_recurring) {
        const recBadge = document.createElement("span");
        recBadge.className = "tb-badge tb-badge-accent";
        recBadge.textContent = "Recurring";
        chWrap.append(recBadge);
      }
      tdCh.append(chWrap);

      const tdAmt = document.createElement("td");
      tdAmt.dataset.label = "Amount";
      tdAmt.className = "num strong";
      tdAmt.textContent = fmtExactUsd(g.amount_usd);

      const handleDeleteGrant = () => {
        const snapshot = [...state.grants];
        scheduleUndoableDelete(`grant:${g.id}`, {
          label: `${fmtUsd(g.amount_usd)} grant to ${g.org_name}`,
          url: `/api/grants/${g.id}`,
          onOptimisticRemove: () => {
            state.grants = state.grants.filter((x) => x.id !== g.id);
            renderLedgerTables();
          },
          onRestore: () => {
            state.grants = snapshot;
            renderLedgerTables();
          },
        });
      };

      /** @type {import("toolbox-ui").ActionMenuItem[]} */
      const grantMenuItems = [
        {
          label: "Edit",
          icon: "edit",
          onSelect: () => appHooks.openGrantModal(g),
        },
        { divider: true },
        {
          label: "Delete",
          icon: "trash",
          tone: "danger",
          onSelect: handleDeleteGrant,
        },
      ];

      /** @type {import("toolbox-ui").CardPrimaryAction[]} */
      const grantCardPrimary = [
        {
          label: "Edit",
          icon: "edit",
          ariaLabel: `Edit ${g.grant_date} grant to ${g.org_name}`,
          onClick: () => appHooks.openGrantModal(g),
        },
        {
          icon: "trash",
          variant: "danger",
          ariaLabel: `Delete ${g.grant_date} grant to ${g.org_name}`,
          title: "Delete grant",
          onClick: handleDeleteGrant,
        },
      ];

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "num actions-col table-actions-cell";
      tdAct.append(
        createOverflowButton({
          items: grantMenuItems,
          ariaLabel: `Actions for ${g.grant_date} grant to ${g.org_name}`,
          title: "Grant actions",
          className: "table-row-more-desktop",
        }),
        createCardActions({
          primary: grantCardPrimary,
          ariaLabel: `Actions for ${g.grant_date} grant to ${g.org_name}`,
          className: "table-row-actions-mobile",
        }),
      );

      tr.append(th, tdOrg, tdCause, tdCh, tdAmt, tdAct);
      gBody.append(tr);
    }
  }

  // Contributions Ledger (scoped to topbar timeframe, with inline cost-basis entry)
  const cBody = $("contributions-tbody");
  cBody.replaceChildren();
  const filteredContribs = _getFilteredContributions();

  if (!filteredContribs.length) {
    const tr = document.createElement("tr");
    const tdEmpty = document.createElement("td");
    tdEmpty.colSpan = 6;
    tdEmpty.className = "muted";
    const ov = state.overview;
    tdEmpty.textContent = ov
      ? `No DAF contributions in ${ov.timeframe_label}. Adjust timeframe above or log a transfer.`
      : "No DAF contributions yet. Import a CSV or log a transfer above.";
    tr.append(tdEmpty);
    cBody.append(tr);
  } else {
    for (const c of filteredContribs) {
      const tr = document.createElement("tr");
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "tnum";
      if (c.date_estimated) {
        const wrap = document.createElement("div");
        wrap.className = "row-inline";
        wrap.style.flexWrap = "nowrap";
        const dIn = applyNoAutofill(document.createElement("input"));
        dIn.type = "date";
        dIn.className = "select-sm inline-date num";
        dIn.value = c.contrib_date;
        dIn.setAttribute("aria-label", `Set exact transfer date for ${c.symbol || "contribution"}`);
        dIn.title = "Schwab exported 01/01/2001 placeholder date — pick exact date to save immediately";
        dIn.addEventListener("change", async () => {
          if (!dIn.value) return;
          try {
            await apiFetch(`/api/contributions/${c.id}`, {
              method: "PATCH",
              body: { contrib_date: dIn.value, date_estimated: false },
            });
            await appHooks.refreshAll();
          } catch (err) {
            showToast({ message: err.message, tone: "danger" });
          }
        });
        const badge = document.createElement("span");
        badge.className = "pill pill-warn";
        badge.textContent = "Est.";
        wrap.append(dIn, badge);
        th.append(wrap);
      } else {
        th.textContent = c.contrib_date;
      }

      const tdAsset = document.createElement("td");
      tdAsset.dataset.label = "Asset";
      const sym = c.symbol || (c.asset_kind === "cash" ? "CASH" : "Security");
      const assetStack = document.createElement("div");
      assetStack.className = "cell-stack";
      const symDiv = document.createElement("div");
      symDiv.className = "strong";
      symDiv.textContent = sym;
      const descDiv = document.createElement("div");
      descDiv.className = "meta-inline";
      descDiv.textContent = c.asset_description || c.asset_source || c.asset_kind || "";
      assetStack.append(symDiv, descDiv);
      tdAsset.append(assetStack);

      const tdSh = document.createElement("td");
      tdSh.dataset.label = "Shares";
      tdSh.className = "num";
      tdSh.textContent =
        c.shares !== null && c.shares !== undefined
          ? Number(c.shares).toLocaleString("en-US", { maximumFractionDigits: 4 })
          : "—";

      const tdFmv = document.createElement("td");
      tdFmv.dataset.label = "FMV";
      tdFmv.className = "num strong";
      tdFmv.textContent = fmtExactUsd(c.fmv_usd);

      const tdBasis = document.createElement("td");
      tdBasis.dataset.label = "Basis / Gain";
      tdBasis.className = "num";
      const isNoncash = c.asset_kind === "stock" || c.asset_kind === "etf_fund";
      if (c.cost_basis_usd !== null && c.cost_basis_usd !== undefined) {
        const basisStack = document.createElement("div");
        basisStack.className = "cell-stack";
        const bDiv = document.createElement("div");
        bDiv.textContent = `${fmtExactUsd(c.cost_basis_usd)} basis`;
        const gDiv = document.createElement("div");
        gDiv.className = "meta-inline text-ok";
        gDiv.textContent = `+${fmtExactUsd(c.avoided_gain_usd)} avoided`;
        basisStack.append(bDiv, gDiv);
        tdBasis.append(basisStack);
      } else if (isNoncash) {
        tdBasis.append(_makeInlineBasisInput(c));
      } else {
        const cashSpan = document.createElement("span");
        cashSpan.className = "muted";
        cashSpan.textContent = c.asset_kind === "cash" ? "Cash transfer" : "Basis not set";
        tdBasis.append(cashSpan);
      }

      const handleDeleteContrib = () => {
        const snapshot = [...state.contributions];
        scheduleUndoableDelete(`contrib:${c.id}`, {
          label: `${fmtUsd(c.fmv_usd)} ${sym} contribution`,
          url: `/api/contributions/${c.id}`,
          onOptimisticRemove: () => {
            state.contributions = state.contributions.filter((x) => x.id !== c.id);
            renderLedgerTables();
          },
          onRestore: () => {
            state.contributions = snapshot;
            renderLedgerTables();
          },
        });
      };

      /** @type {import("toolbox-ui").ActionMenuItem[]} */
      const contribMenuItems = [
        {
          label: "Edit",
          icon: "edit",
          onSelect: () => appHooks.openContribModal(c),
        },
        { divider: true },
        {
          label: "Delete",
          icon: "trash",
          tone: "danger",
          onSelect: handleDeleteContrib,
        },
      ];

      /** @type {import("toolbox-ui").CardPrimaryAction[]} */
      const contribCardPrimary = [
        {
          label: "Edit",
          icon: "edit",
          ariaLabel: `Edit ${sym} contribution`,
          onClick: () => appHooks.openContribModal(c),
        },
        {
          icon: "trash",
          variant: "danger",
          ariaLabel: `Delete ${sym} contribution`,
          title: "Delete contribution",
          onClick: handleDeleteContrib,
        },
      ];

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "num actions-col table-actions-cell";
      tdAct.append(
        createOverflowButton({
          items: contribMenuItems,
          ariaLabel: `Actions for ${sym} contribution`,
          title: "Contribution actions",
          className: "table-row-more-desktop",
        }),
        createCardActions({
          primary: contribCardPrimary,
          ariaLabel: `Actions for ${sym} contribution`,
          className: "table-row-actions-mobile",
        }),
      );

      tr.append(th, tdAsset, tdSh, tdFmv, tdBasis, tdAct);
      cBody.append(tr);
    }
  }

  renderLedgerScopeNote(filteredGrants.length, filteredContribs.length);

  // DAF Checkpoints Ledger
  const ckBody = $("checkpoints-tbody");
  ckBody.replaceChildren();
  const ckpts = state.overview?.checkpoints || [];
  if (!ckpts.length) {
    const tr = document.createElement("tr");
    const tdEmpty = document.createElement("td");
    tdEmpty.colSpan = 5;
    tdEmpty.className = "muted";
    tdEmpty.textContent = "No balance snapshots yet. Import a Positions CSV or add a balance.";
    tr.append(tdEmpty);
    ckBody.append(tr);
  } else {
    for (const ck of ckpts) {
      const tr = document.createElement("tr");
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "tnum";
      th.textContent = ck.as_of_date;

      const tdSrc = document.createElement("td");
      tdSrc.dataset.label = "Source";
      const srcBadge = document.createElement("span");
      srcBadge.className = "badge";
      srcBadge.textContent = ck.source === "csv" ? "Positions CSV" : "Manual";
      tdSrc.append(srcBadge);

      const tdNote = document.createElement("td");
      tdNote.dataset.label = "Holdings";
      const hSummary = (ck.holdings || []).map((h) => `${h.symbol}: ${fmtExactUsd(h.market_value_usd)}`).join(" · ");
      tdNote.textContent = hSummary || ck.notes || "—";

      const tdBal = document.createElement("td");
      tdBal.dataset.label = "Balance";
      tdBal.className = "num strong";
      tdBal.textContent = fmtExactUsd(ck.balance_usd);

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "num actions-col";
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
      delBtn.setAttribute("aria-label", "Delete balance checkpoint");
      delBtn.append(tbIcon("trash", "sm"));
      delBtn.addEventListener("click", async () => {
        const ok = await confirmAction({
          title: "Delete Checkpoint",
          message: `Remove the ${ck.as_of_date} DAF balance snapshot (${fmtExactUsd(ck.balance_usd)})?`,
          confirmLabel: "Delete",
        });
        if (!ok) return;
        await apiFetch(`/api/daf-checkpoints/${ck.id}`, { method: "DELETE" });
        await appHooks.refreshAll();
      });
      tdAct.append(delBtn);
      tr.append(th, tdSrc, tdNote, tdBal, tdAct);
      ckBody.append(tr);
    }
  }
}

export function renderLedgerTables() {
  preserveViewportState(
    document.querySelector(".workspace-main, .main-pane"),
    _renderLedgerTablesInner,
    { focusContainer: $("panel-ledger") },
  );
}

/* ── GIVING-1: Interactive Grant Docket & Pro-Forma Cause Rebalancer ── */

function _computeUnderweightSplit(slate, itemsDraft, causeAllocation) {
  const unrecorded = itemsDraft.filter((it) => !it.submitted_grant_id);
  if (!unrecorded.length) return false;

  const recordedSum = itemsDraft
    .filter((it) => Boolean(it.submitted_grant_id))
    .reduce((s, it) => s + Math.max(0, Number(it.amount_usd) || 0), 0);
  const currentUnrecSum = unrecorded.reduce((s, it) => s + Math.max(0, Number(it.amount_usd) || 0), 0);
  const targetBudget = Number(slate.target_budget_usd || 0) > recordedSum
    ? Number(slate.target_budget_usd) - recordedSum
    : currentUnrecSum;
  if (targetBudget <= 0) return false;

  const baseTotal = (causeAllocation || []).reduce((s, c) => s + Number(c.actual_usd || 0), 0);
  const proTotal = baseTotal + targetBudget;

  /** @type {Map<string, number>} */
  const deficits = new Map();
  let sumDeficit = 0;
  for (const c of causeAllocation || []) {
    const cid = c.id || "unassigned";
    const wantUsd = (Number(c.target_pct || 0) / 100) * proTotal;
    const gap = Math.max(0, wantUsd - Number(c.actual_usd || 0));
    deficits.set(cid, gap);
    sumDeficit += gap;
  }

  /** @type {Map<string, number>} */
  const causeItemCounts = new Map();
  for (const it of unrecorded) {
    const cid = it.cause_bucket_id || "unassigned";
    causeItemCounts.set(cid, (causeItemCounts.get(cid) || 0) + 1);
  }

  // Compute raw weight per unrecorded item based on cause deficit
  const weights = unrecorded.map((it) => {
    const cid = it.cause_bucket_id || "unassigned";
    const cnt = causeItemCounts.get(cid) || 1;
    return sumDeficit > 0 ? (deficits.get(cid) || 0) / cnt : 1;
  });
  const totalWeight = weights.reduce((s, w) => s + w, 0);

  const step = targetBudget >= 500 ? 50 : 10;
  let allocated = 0;
  unrecorded.forEach((it, idx) => {
    const share = totalWeight > 0 ? weights[idx] / totalWeight : 1 / unrecorded.length;
    const rounded = Math.max(step, Math.round((share * targetBudget) / step) * step);
    it.amount_usd = rounded;
    allocated += rounded;
  });

  // Reconcile rounding remainder onto the item with largest deficit weight
  const remainder = Math.round((targetBudget - allocated) / step) * step;
  if (remainder !== 0 && unrecorded.length > 0) {
    let bestIdx = 0;
    for (let i = 1; i < weights.length; i += 1) {
      if (weights[i] > weights[bestIdx]) bestIdx = i;
    }
    unrecorded[bestIdx].amount_usd = Math.max(step, unrecorded[bestIdx].amount_usd + remainder);
  }
  return true;
}

async function _persistSlateDraft(slate, itemsDraft) {
  return apiFetch(`/api/slates/${slate.id}`, {
    method: "PUT",
    body: {
      title: slate.title,
      target_budget_usd: Number(slate.target_budget_usd || 0),
      notes: slate.notes || "",
      items: itemsDraft.map((it) => ({
        item_id: it.id || undefined,
        org_id: it.org_id,
        amount_usd: Math.max(1, Number(it.amount_usd) || 0),
        designation: it.designation || "",
        rationale: it.rationale || "",
      })),
    },
  });
}

function _buildSlateDocketCard(s) {
  const ov = state.overview || {};
  const kpis = ov.kpis || {};
  const causes = ov.cause_allocation || [];
  const orgById = new Map((ov.organizations || []).map((o) => [o.id, o]));
  const dafProvider = ov.settings?.daf_provider || "your DAF portal";

  const itemsDraft = (s.items || []).map((it) => ({ ...it }));
  let draftDirty = false;
  let saveQueue = Promise.resolve();
  const flushDraft = () => {
    if (!draftDirty) return saveQueue;
    draftDirty = false;
    const snap = itemsDraft.map((it) => ({ ...it }));
    const next = saveQueue
      .catch(() => null)
      .then(async () => {
        try {
          const saved = await _persistSlateDraft(s, snap);
          if (saved && Array.isArray(saved.items)) {
            saved.items.forEach((srv, idx) => {
              if (itemsDraft[idx]) {
                itemsDraft[idx].id = srv.id;
                itemsDraft[idx].submitted_grant_id = srv.submitted_grant_id || "";
              }
            });
          }
          return saved;
        } catch (err) {
          draftDirty = true;
          throw err;
        }
      });
    saveQueue = next;
    return next;
  };

  if (!state.slateChannelById[s.id]) state.slateChannelById[s.id] = "daf";
  if (!state.slateDateById[s.id]) state.slateDateById[s.id] = _localTodayIso();

  const card = document.createElement("section");
  card.className = "card slate-docket-card";
  card.setAttribute("aria-label", `Grant docket ${s.title}`);

  // Header
  const head = document.createElement("div");
  head.className = "card-head";

  const headLeft = document.createElement("div");
  const titleRow = document.createElement("div");
  titleRow.className = "row-inline";
  const titleH = document.createElement("h3");
  titleH.className = "card-title";
  titleH.textContent = s.title || "Grant Slate";
  const statusBadge = document.createElement("span");
  statusBadge.className = "tb-badge tb-badge-accent";
  titleRow.append(titleH, statusBadge);
  headLeft.append(titleRow);
  if (s.notes) {
    const notesP = document.createElement("p");
    notesP.className = "card-sub";
    notesP.textContent = s.notes;
    headLeft.append(notesP);
  }

  const headActs = document.createElement("div");
  headActs.className = "row-inline docket-head-actions";

  const rebalanceBtn = document.createElement("button");
  rebalanceBtn.type = "button";
  rebalanceBtn.className = "btn btn-sm";
  rebalanceBtn.textContent = "Fill Gaps";
  rebalanceBtn.title = "Rebalance remaining lines toward underweight causes";
  rebalanceBtn.setAttribute("aria-label", "Fill underweight cause gaps");

  const recordAllBtn = document.createElement("button");
  recordAllBtn.type = "button";
  recordAllBtn.className = "btn btn-primary btn-sm";

  const handleDeleteSlate = async () => {
    const ok = await confirmAction({
      title: "Delete Grant Slate",
      message: `Delete grant slate "${s.title}"? (Already recorded grants remain in your ledger.)`,
      confirmLabel: "Delete",
    });
    if (!ok) return;
    await apiFetch(`/api/slates/${s.id}`, { method: "DELETE" });
    await appHooks.refreshAll();
  };

  if (s.status !== "executed") {
    /** @type {import("toolbox-ui").ActionMenuItem[]} */
    const slateMenuItems = [
      {
        label: "Edit Slate",
        icon: "edit",
        onSelect: () => appHooks.openSlateModal(s),
      },
      { divider: true },
      {
        label: "Delete Slate",
        icon: "trash",
        tone: "danger",
        onSelect: handleDeleteSlate,
      },
    ];
    const moreBtn = createOverflowButton({
      items: slateMenuItems,
      ariaLabel: `More actions for ${s.title || "grant slate"}`,
      title: "More actions",
      className: "docket-more-btn",
    });
    headActs.append(rebalanceBtn, recordAllBtn, moreBtn);
  } else {
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
    delBtn.setAttribute("aria-label", `Delete slate ${s.title}`);
    delBtn.append(tbIcon("trash", "sm"));
    delBtn.addEventListener("click", handleDeleteSlate);
    headActs.append(delBtn);
  }
  head.append(headLeft, headActs);

  // Progress bar (CORE compositor-only scaleX)
  const progTrack = document.createElement("div");
  progTrack.className = "tb-progress";
  progTrack.setAttribute("aria-hidden", "true");
  const progFill = document.createElement("div");
  progFill.className = "tb-progress-fill docket-progress-fill";
  progTrack.append(progFill);

  // Live Pro-Forma Impact Strip (3 cards)
  const strip = document.createElement("div");
  strip.className = "proforma-strip";

  const mPlannedBox = document.createElement("div");
  mPlannedBox.className = "metric-box";
  const mPlannedLbl = document.createElement("span");
  mPlannedLbl.className = "metric-label";
  mPlannedLbl.textContent = "Docket Planned vs. Budget";
  const mPlannedVal = document.createElement("div");
  mPlannedVal.className = "metric-val num";
  const mPlannedSub = document.createElement("div");
  mPlannedSub.className = "metric-sub row-inline";
  mPlannedBox.append(mPlannedLbl, mPlannedVal, mPlannedSub);

  const mDafBox = document.createElement("div");
  mDafBox.className = "metric-box";
  const mDafLbl = document.createElement("span");
  mDafLbl.className = "metric-label";
  mDafLbl.textContent = "DAF Balance After Docket";
  const mDafVal = document.createElement("div");
  mDafVal.className = "metric-val num";
  const mDafSub = document.createElement("div");
  mDafSub.className = "metric-sub";
  mDafBox.append(mDafLbl, mDafVal, mDafSub);

  const mPayoutBox = document.createElement("div");
  mPayoutBox.className = "metric-box";
  const mPayoutLbl = document.createElement("span");
  mPayoutLbl.className = "metric-label";
  mPayoutLbl.textContent = "Trailing Payout Ratio";
  const mPayoutVal = document.createElement("div");
  mPayoutVal.className = "metric-val num row-inline";
  const mPayoutSub = document.createElement("div");
  mPayoutSub.className = "metric-sub";
  mPayoutBox.append(mPayoutLbl, mPayoutVal, mPayoutSub);

  strip.append(mPlannedBox, mDafBox, mPayoutBox);

  // Pro-Forma Cause Allocation Preview
  const pfWell = document.createElement("div");
  pfWell.className = "card-well docket-proforma-well";
  const pfHead = document.createElement("div");
  pfHead.className = "card-head";
  const pfTitleWrap = document.createElement("div");
  const pfTitle = document.createElement("strong");
  pfTitle.style.fontSize = "0.84rem";
  pfTitle.textContent = "Pro-Forma Cause Allocation (Actual + Remaining Docket)";
  const pfHint = document.createElement("span");
  pfHint.className = "meta-inline";
  pfHint.style.marginLeft = "0.45rem";
  pfHint.textContent = "Vertical ticks mark target weights";
  pfTitleWrap.append(pfTitle, pfHint);
  const driftBadge = document.createElement("span");
  driftBadge.className = "tb-delta-flat";
  pfHead.append(pfTitleWrap, driftBadge);

  const stackedMixBar = document.createElement("div");
  stackedMixBar.className = "tb-stacked-bar";
  stackedMixBar.setAttribute("role", "img");
  stackedMixBar.setAttribute("aria-label", "Pro-forma giving mix by cause bucket");

  const pfCausesHost = document.createElement("div");
  pfCausesHost.className = "proforma-causes";

  pfWell.append(pfHead, stackedMixBar, pfCausesHost);

  // Portal Handoff Execution Bar
  const execBar = document.createElement("form");
  execBar.className = "exec-bar";
  execBar.setAttribute("autocomplete", "off");
  execBar.addEventListener("submit", (e) => e.preventDefault());

  const execLeft = document.createElement("div");
  execLeft.className = "row-inline";
  const execStrong = document.createElement("span");
  execStrong.className = "strong";
  execStrong.style.fontSize = "0.8rem";
  execStrong.textContent = "Portal Handoff:";
  const execHint = document.createElement("span");
  execHint.className = "muted";
  execHint.style.fontSize = "0.78rem";
  execHint.textContent = `Copy EIN & designation into ${dafProvider}, then record each line.`;
  execLeft.append(execStrong, execHint);

  const execRight = document.createElement("div");
  execRight.className = "row-inline";
  const dateLbl = document.createElement("label");
  dateLbl.className = "muted";
  dateLbl.style.fontSize = "0.78rem";
  dateLbl.textContent = "Date";
  const dateIn = applyNoAutofill(document.createElement("input"));
  dateIn.type = "date";
  dateIn.className = "select-sm num";
  dateIn.value = state.slateDateById[s.id];
  dateIn.setAttribute("aria-label", `Grant execution date for ${s.title}`);
  dateLbl.append(dateIn);

  const chSel = document.createElement("select");
  chSel.className = "select-sm";
  chSel.setAttribute("aria-label", `Grant execution channel for ${s.title}`);
  chSel.append(
    new Option("DAF Grant", "daf"),
    new Option("Direct Donation", "direct"),
    new Option("Employer Match", "employer_match"),
  );
  chSel.value = state.slateChannelById[s.id];

  execRight.append(dateLbl, chSel);
  execBar.append(execLeft, execRight);

  // Docket Items List
  const itemsHost = document.createElement("div");
  itemsHost.className = "docket-list";

  const updateProForma = () => {
    const channel = chSel.value;
    const totalCount = itemsDraft.length;
    const recordedItems = itemsDraft.filter((it) => Boolean(it.submitted_grant_id));
    const remainingItems = itemsDraft.filter((it) => !it.submitted_grant_id);
    const totalPlanned = itemsDraft.reduce((sum, it) => sum + Math.max(0, Number(it.amount_usd) || 0), 0);
    const remainingUsd = remainingItems.reduce((sum, it) => sum + Math.max(0, Number(it.amount_usd) || 0), 0);
    const budget = Number(s.target_budget_usd || 0);

    const isFullyExecuted = totalCount > 0 && remainingItems.length === 0;
    if (isFullyExecuted) {
      statusBadge.className = "tb-badge tb-badge-ok";
      statusBadge.textContent = `Executed · ${totalCount} of ${totalCount} Recorded`;
    } else {
      statusBadge.className = "tb-badge tb-badge-accent";
      statusBadge.textContent = `Draft · ${recordedItems.length} of ${totalCount} Recorded`;
    }
    execBar.hidden = isFullyExecuted;

    progFill.style.setProperty("--progress", String(totalCount > 0 ? recordedItems.length / totalCount : 0));
    rebalanceBtn.disabled = remainingItems.length === 0;
    recordAllBtn.disabled = remainingItems.length === 0;
    recordAllBtn.textContent =
      remainingItems.length === 0 ? "All Recorded" : `Record Remaining (${remainingItems.length})`;

    // Metric 1: Planned vs Budget
    mPlannedVal.textContent = budget > 0 ? `${fmtUsd(totalPlanned)} / ${fmtUsd(budget)}` : fmtUsd(totalPlanned);
    mPlannedSub.replaceChildren();
    if (budget > 0) {
      const diff = totalPlanned - budget;
      const dBadge = document.createElement("span");
      if (Math.abs(diff) < 1) {
        dBadge.className = "tb-delta-pos";
        dBadge.textContent = "On budget";
      } else if (diff > 0) {
        dBadge.className = "tb-delta-neg";
        dBadge.textContent = `+${fmtUsd(diff)} over`;
      } else {
        dBadge.className = "tb-delta-flat";
        dBadge.textContent = `${fmtUsd(Math.abs(diff))} under`;
      }
      const cntSpan = document.createElement("span");
      cntSpan.textContent = `${totalCount} org${totalCount === 1 ? "" : "s"}`;
      mPlannedSub.append(dBadge, cntSpan);
    } else {
      mPlannedSub.textContent = `${totalCount} organization${totalCount === 1 ? "" : "s"} · ${fmtUsd(remainingUsd)} remaining`;
    }

    // Metric 2: DAF Balance After Docket
    const dafOut = channel === "daf" ? remainingUsd : 0;
    const baseBal = kpis.daf_balance_usd;
    if (baseBal !== null && baseBal !== undefined) {
      const afterBal = Math.max(0, Number(baseBal) - dafOut);
      if (channel === "daf" && dafOut > 0) {
        mDafVal.textContent = `${fmtUsd(baseBal)} → ${fmtUsd(afterBal)}`;
      } else {
        mDafVal.textContent = `${fmtUsd(baseBal)}${channel !== "daf" ? " (unchanged)" : ""}`;
      }
      const monthlyBurn =
        Number(kpis.recurring_monthly_daf_usd || 0) ||
        (Number(kpis.daf_granted_usd || 0) > 0 && Number(ov.active_months || 12) > 0
          ? Number(kpis.daf_granted_usd) / Number(ov.active_months)
          : 0);
      if (channel === "daf") {
        mDafSub.textContent =
          monthlyBurn > 0
            ? `Leaves ~${(afterBal / monthlyBurn).toFixed(1)} mo recurring grant runway`
            : "Disburses from DAF (deducted on inflow)";
      } else if (channel === "direct") {
        mDafSub.textContent = "Direct channel preserves DAF balance · deductible in grant year";
      } else {
        mDafSub.textContent = "Employer match preserves DAF balance · non-deductible by donor";
      }
    } else {
      mDafVal.textContent = "—";
      mDafSub.textContent = "Import Positions CSV or log a DAF balance checkpoint";
    }

    // Metric 3: Trailing Payout Ratio
    const baseContribs = Number(kpis.total_contributed_usd || 0);
    const baseDafGrants = Number(kpis.daf_granted_usd || 0);
    mPayoutVal.replaceChildren();
    if (baseContribs > 0) {
      const basePct = Math.round((baseDafGrants / baseContribs) * 100);
      const afterPct = Math.round(((baseDafGrants + dafOut) / baseContribs) * 100);
      const txt = document.createElement("span");
      txt.textContent = channel === "daf" && dafOut > 0 ? `${basePct}% → ${afterPct}%` : `${basePct}%`;
      mPayoutVal.append(txt);
      if (channel === "daf" && afterPct !== basePct) {
        const dP = document.createElement("span");
        dP.className = afterPct >= 75 ? "tb-delta-pos" : "tb-delta-flat";
        dP.textContent = `+${afterPct - basePct} pp`;
        mPayoutVal.append(dP);
      }
      if (channel !== "daf") {
        mPayoutSub.textContent =
          channel === "direct"
            ? "Direct donations count toward Schedule A, not DAF payout ratio"
            : "Employer matches do not affect DAF payout ratio";
      } else if (afterPct >= 75) {
        mPayoutSub.textContent = basePct < 75 ? "Clears <75% pacing radar warning" : "Healthy annual DAF payout pacing";
      } else {
        mPayoutSub.textContent = "Still below 75% annual payout pacing";
      }
    } else {
      mPayoutVal.textContent = "—";
      mPayoutSub.textContent = "No DAF contributions recorded in active timeframe";
    }

    // Pro-Forma Cause Allocation Bars & CORE-4 Stacked Bar
    const baseGrantTotal = causes.reduce((acc, c) => acc + Number(c.actual_usd || 0), 0);
    const proTotal = baseGrantTotal + remainingUsd;
    const addedByCause = new Map();
    for (const it of remainingItems) {
      const cid = it.cause_bucket_id || "unassigned";
      addedByCause.set(cid, (addedByCause.get(cid) || 0) + Math.max(0, Number(it.amount_usd) || 0));
    }

    const visibleCauses = causes.filter(
      (c) =>
        Number(c.actual_usd || 0) > 0 ||
        Number(c.target_pct || 0) > 0 ||
        Number(addedByCause.get(c.id || "unassigned") || 0) > 0,
    );

    stackedMixBar.replaceChildren();
    pfCausesHost.replaceChildren();

    let maxBeforeDrift = 0;
    let maxAfterDrift = 0;
    const maxScale = Math.max(
      45,
      ...visibleCauses.map((c) => {
        const key = c.id || "unassigned";
        const added = Number(addedByCause.get(key) || 0);
        const beforePct = baseGrantTotal > 0 ? (Number(c.actual_usd || 0) / baseGrantTotal) * 100 : 0;
        const afterPct = proTotal > 0 ? ((Number(c.actual_usd || 0) + added) / proTotal) * 100 : 0;
        return Math.max(beforePct, afterPct, Number(c.target_pct || 0));
      }),
    );

    for (const c of visibleCauses) {
      const key = c.id || "unassigned";
      const added = Number(addedByCause.get(key) || 0);
      const beforePct = baseGrantTotal > 0 ? (Number(c.actual_usd || 0) / baseGrantTotal) * 100 : 0;
      const afterPct = proTotal > 0 ? ((Number(c.actual_usd || 0) + added) / proTotal) * 100 : 0;
      const targetPct = Number(c.target_pct || 0);
      maxBeforeDrift = Math.max(maxBeforeDrift, Math.abs(beforePct - targetPct));
      maxAfterDrift = Math.max(maxAfterDrift, Math.abs(afterPct - targetPct));

      if (afterPct > 0.2) {
        const seg = document.createElement("span");
        seg.className = "tb-stacked-seg";
        seg.style.setProperty("--seg", `${afterPct.toFixed(2)}%`);
        seg.style.setProperty("--seg-color", c.color || "var(--accent)");
        seg.title = `${c.name}: ${afterPct.toFixed(1)}%`;
        stackedMixBar.append(seg);
      }

      const row = document.createElement("div");
      row.className = "docket-cause-row";

      const rowHead = document.createElement("div");
      rowHead.className = "docket-cause-head";
      const cLeft = document.createElement("span");
      cLeft.className = "swatch-label";
      const sw = document.createElement("span");
      sw.className = "swatch";
      sw.style.background = c.color || "var(--accent)";
      const cName = document.createElement("strong");
      cName.textContent = c.name;
      cLeft.append(sw, cName);

      const cRight = document.createElement("span");
      cRight.className = "num muted";
      const afterStrong = document.createElement("strong");
      afterStrong.style.color = "var(--text)";
      afterStrong.textContent = `${afterPct.toFixed(1)}%`;
      cRight.append(`${beforePct.toFixed(1)}% → `, afterStrong, ` (tgt ${targetPct.toFixed(0)}%)`);
      rowHead.append(cLeft, cRight);

      const track = document.createElement("div");
      track.className = "cause-bar-track";
      const solid = document.createElement("div");
      solid.className = "cause-bar-fill";
      solid.style.background = c.color || "var(--accent)";
      solid.style.setProperty("--bar-scale", String(Math.min(1, Math.min(beforePct, afterPct) / maxScale)));
      track.append(solid);

      if (afterPct > beforePct) {
        const addedEl = document.createElement("div");
        addedEl.className = "cause-bar-added";
        addedEl.style.backgroundColor = c.color || "var(--accent)";
        addedEl.style.left = `${Math.min(100, (beforePct / maxScale) * 100)}%`;
        addedEl.style.width = `${Math.min(100, ((afterPct - beforePct) / maxScale) * 100)}%`;
        track.append(addedEl);
      }

      if (targetPct > 0) {
        const tick = document.createElement("div");
        tick.className = "cause-target-marker";
        tick.style.left = `${Math.min(99, (targetPct / maxScale) * 100)}%`;
        tick.title = `Target ${targetPct.toFixed(1)}%`;
        track.append(tick);
      }

      row.append(rowHead, track);
      pfCausesHost.append(row);
    }

    if (visibleCauses.length && !isFullyExecuted) {
      pfWell.hidden = false;
      driftBadge.className =
        maxAfterDrift < maxBeforeDrift - 0.05
          ? "tb-delta-pos"
          : maxAfterDrift > maxBeforeDrift + 0.05
            ? "tb-delta-neg"
            : "tb-delta-flat";
      driftBadge.textContent = `Max drift: ${maxBeforeDrift.toFixed(1)} pp → ${maxAfterDrift.toFixed(1)} pp`;
    } else {
      pfWell.hidden = true;
    }
  };

  const renderDocketItems = () => {
    itemsHost.replaceChildren();
    if (!itemsDraft.length) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "No planned grants in this slate yet. Click Edit to add lines.";
      itemsHost.append(p);
      return;
    }

    for (const it of itemsDraft) {
      const isRecorded = Boolean(it.submitted_grant_id);
      const orgObj = orgById.get(it.org_id);
      const einFormatted = it.org_ein_formatted || orgObj?.ein_formatted || "";

      const itemCard = document.createElement("div");
      itemCard.className = `docket-item${isRecorded ? " recorded" : ""}`;

      const left = document.createElement("div");
      left.className = "docket-item-left";

      const orgHead = document.createElement("div");
      orgHead.className = "docket-org-head";
      const sw = document.createElement("span");
      sw.className = "swatch";
      sw.style.background = it.cause_color || orgObj?.cause_color || "var(--accent)";
      sw.style.marginTop = "0";
      orgHead.append(sw);
      if (it.org_id) {
        orgHead.append(createOrgLink(it.org_id, it.org_name, { className: "org-link docket-org-name" }));
      } else {
        const nmSp = document.createElement("span");
        nmSp.className = "docket-org-name";
        nmSp.textContent = it.org_name || "";
        orgHead.append(nmSp);
      }

      const vText = verdictLabel(it.org_verdict || orgObj?.verdict);
      const scoreStr =
        orgObj?.avg_score !== null && orgObj?.avg_score !== undefined ? ` · ${orgObj.avg_score.toFixed(1)}/5` : "";
      const vBadge = document.createElement("span");
      vBadge.className = "tb-badge num";
      vBadge.textContent = `${vText}${scoreStr}`;
      orgHead.append(vBadge);

      if (it.cause_name) {
        const cTag = document.createElement("span");
        cTag.className = "meta-inline";
        cTag.style.marginTop = "0";
        cTag.textContent = it.cause_name;
        orgHead.append(cTag);
      }

      // Portal Copy Chips (CORE-4 .tb-copy-chip wired via wireCopyButtons)
      const chips = document.createElement("div");
      chips.className = "portal-chips";

      if (einFormatted) {
        const einChip = document.createElement("button");
        einChip.type = "button";
        einChip.className = "tb-copy-chip docket-copy-chip";
        einChip.dataset.copy = einFormatted;
        einChip.dataset.copyLabel = `EIN ${einFormatted}`;
        const einLbl = document.createElement("span");
        einLbl.className = "chip-lbl";
        einLbl.textContent = "EIN";
        const einCode = document.createElement("code");
        einCode.textContent = einFormatted;
        einChip.append(tbIcon("copy", { size: "sm" }), einLbl, einCode);
        chips.append(einChip);
      } else {
        const noEin = document.createElement("span");
        noEin.className = "tb-badge";
        noEin.textContent = "No EIN linked";
        chips.append(noEin);
      }

      const desValue = (it.designation || "").trim() || "Where needed most";
      const desChip = document.createElement("button");
      desChip.type = "button";
      desChip.className = "tb-copy-chip docket-copy-chip";
      desChip.dataset.copy = desValue;
      desChip.dataset.copyLabel = "Designation";
      const desLbl = document.createElement("span");
      desLbl.className = "chip-lbl";
      desLbl.textContent = "Designation:";
      const desValSpan = document.createElement("span");
      desValSpan.textContent = desValue;
      desChip.append(tbIcon("copy", { size: "sm" }), desLbl, desValSpan);
      chips.append(desChip);

      left.append(orgHead, chips);

      if (it.rationale) {
        const ratDiv = document.createElement("div");
        ratDiv.className = "docket-rationale";
        ratDiv.textContent = `Rationale: ${it.rationale}`;
        left.append(ratDiv);
      }

      // Right controls: inline $ amount + Record Grant / Undo
      const right = document.createElement("div");
      right.className = "docket-right";

      const amtWrap = document.createElement("div");
      amtWrap.className = "amt-wrap";
      const dollar = document.createElement("span");
      dollar.className = "muted";
      dollar.textContent = "$";
      const amtIn = applyNoAutofill(document.createElement("input"));
      amtIn.type = "number";
      amtIn.min = "1";
      amtIn.step = "50";
      amtIn.value = String(it.amount_usd ?? "");
      amtIn.disabled = isRecorded;
      amtIn.className = "amt-input num";
      amtIn.setAttribute("aria-label", `Grant amount for ${it.org_name}`);
      amtIn.addEventListener("input", () => {
        const nextVal = Math.max(0, Number(amtIn.value) || 0);
        it.amount_usd = nextVal;
        draftDirty = true;
        updateProForma();
      });
      amtIn.addEventListener("change", async () => {
        if (!draftDirty || isRecorded) return;
        if (Number(it.amount_usd) <= 0) {
          showToast({ message: "Grant amount must be positive.", tone: "danger" });
          return;
        }
        try {
          await flushDraft();
        } catch (err) {
          showToast({ message: err.message, tone: "danger" });
        }
      });
      amtWrap.append(dollar, amtIn);

      const actBtn = document.createElement("button");
      actBtn.type = "button";
      if (isRecorded) {
        actBtn.className = "btn btn-ok btn-sm";
        const lblSpan = document.createElement("span");
        lblSpan.textContent = "Recorded · Undo";
        actBtn.append(tbIcon("check", "sm"), lblSpan);
        actBtn.addEventListener("click", async () => {
          const ok = await confirmAction({
            title: "Undo Recorded Grant",
            message: `Remove the recorded ${fmtUsd(it.amount_usd)} grant to ${it.org_name} from your Grants Ledger and mark this docket line pending again?`,
            confirmLabel: "Undo Grant",
            danger: true,
          });
          if (!ok) return;
          try {
            await apiFetch(`/api/grants/${encodeURIComponent(it.submitted_grant_id)}`, { method: "DELETE" });
            await appHooks.refreshAll();
          } catch (err) {
            showToast({ message: err.message, tone: "danger" });
          }
        });
      } else {
        actBtn.className = "btn btn-primary btn-sm";
        const lblSpan = document.createElement("span");
        lblSpan.textContent = "Record Grant";
        actBtn.append(tbIcon("check", "sm"), lblSpan);
        actBtn.addEventListener("click", async () => {
          if (Number(it.amount_usd) <= 0) {
            showToast({ message: "Enter a positive amount before recording.", tone: "danger" });
            return;
          }
          actBtn.disabled = true;
          try {
            await flushDraft();
            const gDate = dateIn.value || _localTodayIso();
            const ch = chSel.value || "daf";
            await apiFetch(`/api/slates/${s.id}/execute`, {
              method: "POST",
              body: { item_ids: [it.id], grant_date: gDate, channel: ch },
            });
            await appHooks.refreshAll();
          } catch (err) {
            showToast({ message: err.message, tone: "danger" });
            actBtn.disabled = false;
          }
        });
      }

      right.append(amtWrap, actBtn);
      itemCard.append(left, right);
      itemsHost.append(itemCard);
    }
  };

  rebalanceBtn.addEventListener("click", async () => {
    const changed = _computeUnderweightSplit(s, itemsDraft, causes);
    if (!changed) {
      showToast({ message: "Add at least one unrecorded line with a target budget first.", tone: "warm" });
      return;
    }
    draftDirty = true;
    updateProForma();
    renderDocketItems();
    try {
      await flushDraft();
      await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
  });

  recordAllBtn.addEventListener("click", async () => {
    const rem = itemsDraft.filter((it) => !it.submitted_grant_id);
    if (!rem.length) return;
    const remSum = rem.reduce((acc, it) => acc + Math.max(0, Number(it.amount_usd) || 0), 0);
    const ch = chSel.value || "daf";
    const gDate = dateIn.value || _localTodayIso();
    const chName = { daf: "DAF", direct: "Direct", employer_match: "Employer Match" }[ch] || ch;
    const ok = await confirmAction({
      title: "Record Remaining Docket Grants",
      message: `Record ${rem.length} remaining grant${rem.length === 1 ? "" : "s"} (${fmtUsd(remSum)}) via ${chName} on ${gDate}?`,
      confirmLabel: "Record Grants",
      danger: false,
    });
    if (!ok) return;
    recordAllBtn.disabled = true;
    try {
      await flushDraft();
      await apiFetch(`/api/slates/${s.id}/execute`, {
        method: "POST",
        body: { item_ids: rem.map((it) => it.id), grant_date: gDate, channel: ch },
      });
      showToast({ message: `Recorded ${rem.length} grant(s) from "${s.title}".`, tone: "ok" });
      await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
      recordAllBtn.disabled = false;
    }
  });

  dateIn.addEventListener("change", () => {
    state.slateDateById[s.id] = dateIn.value || _localTodayIso();
  });
  chSel.addEventListener("change", () => {
    state.slateChannelById[s.id] = chSel.value;
    updateProForma();
  });

  card.append(head, progTrack, strip, pfWell, execBar, itemsHost);
  updateProForma();
  renderDocketItems();
  return card;
}

export function renderSlates() {
  const host = $("slates-list");
  host.replaceChildren();
  const slates = state.overview?.slates || [];
  if (!slates.length) {
    const div = document.createElement("div");
    div.className = "card";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No grant slates yet. Create one manually or draft one with the AI Advisor.";
    div.append(p);
    host.append(div);
    return;
  }

  for (const s of slates) {
    host.append(_buildSlateDocketCard(s));
  }
}

/* ── GIVING-3: Year-End Tax Substantiation Worksheet & Inline Lot Reconciliation ── */

export function renderTaxSheet() {
  const ov = state.overview;
  if (!ov) return;

  const yrSel = $("tax-year-select");
  const years = ov.available_years?.length ? ov.available_years : [new Date().getFullYear()];
  yrSel.replaceChildren();
  for (const y of years) {
    yrSel.append(new Option(`Tax Year ${y}`, String(y)));
  }
  if (!state.taxYear || !years.map(String).includes(String(state.taxYear))) {
    state.taxYear =
      state.timeframe === "full_year" && state.year && years.map(String).includes(String(state.year))
        ? String(state.year)
        : String(years[0]);
  }
  yrSel.value = String(state.taxYear);
  const activeYr = String(state.taxYear);

  const exportLink = $("tax-export-csv-btn");
  if (exportLink) {
    exportLink.href = `/api/export?format=tax_csv&year=${encodeURIComponent(activeYr)}`;
  }

  const dafProvider = ov.settings?.daf_provider || "Donor-Advised Fund";
  const ltcgRatePct = Number(ov.settings?.ltcg_rate_pct ?? 23.8);
  $("tax-print-heading").textContent = `Charitable Tax Substantiation Worksheet — Tax Year ${activeYr}`;
  $("tax-print-meta").textContent = `DAF Sponsor: ${dafProvider} · Prepared ${_localTodayIso()}`;
  $("tax-sponsor-sub").textContent =
    `Sponsor: ${dafProvider} · Valuation method: Mean market price on transfer date`;

  const contribs = (state.taxSheetContribs || []).filter(
    (c) => !String(c.status || "").toLowerCase().includes("cancel"),
  );
  const grants = (state.taxSheetGrants || []).filter((g) => g.status !== "cancelled");

  const noncashLots = contribs.filter((c) => c.asset_kind === "stock" || c.asset_kind === "etf_fund");
  const cashContribs = contribs.filter((c) => c.asset_kind !== "stock" && c.asset_kind !== "etf_fund");
  const directGifts = grants.filter((g) => g.channel === "direct");
  const dafGrants = grants.filter((g) => g.channel === "daf");
  const matchGrants = grants.filter((g) => g.channel === "employer_match");

  const stockFmv = noncashLots.reduce((s, c) => s + Number(c.fmv_usd || 0), 0);
  const cashContribFmv = cashContribs.reduce((s, c) => s + Number(c.fmv_usd || 0), 0);
  const totalContribFmv = stockFmv + cashContribFmv;
  const directSum = directGifts.reduce((s, g) => s + Number(g.amount_usd || 0), 0);
  const totalDeductible = totalContribFmv + directSum;
  const dafGrantsSum = dafGrants.reduce((s, g) => s + Number(g.amount_usd || 0), 0);
  const matchGrantsSum = matchGrants.reduce((s, g) => s + Number(g.amount_usd || 0), 0);

  const avoidedGain = noncashLots.reduce((s, c) => {
    if (c.cost_basis_usd === null || c.cost_basis_usd === undefined) return s;
    return s + Math.max(0, Number(c.fmv_usd || 0) - Number(c.cost_basis_usd || 0));
  }, 0);
  const ltcgSaved = avoidedGain * (ltcgRatePct / 100);

  $("tax-k-deductible").textContent = fmtUsd(totalDeductible);
  $("tax-k-deductible-sub").textContent = `${fmtUsd(totalContribFmv)} DAF inflow + ${fmtUsd(directSum)} direct`;
  $("tax-k-stock-fmv").textContent = fmtUsd(stockFmv);
  $("tax-k-stock-sub").textContent =
    stockFmv > 500
      ? "Form 8283 Sec. A required (>$500)"
      : noncashLots.length
        ? `${noncashLots.length} noncash transfer(s)`
        : "No noncash stock transfers";
  $("tax-k-avoided-gain").textContent = fmtUsd(avoidedGain);
  $("tax-k-ltcg-saved").textContent = `Est. ${fmtUsd(ltcgSaved)} LTCG saved (${ltcgRatePct.toFixed(1)}%)`;
  $("tax-k-daf-grants").textContent = fmtUsd(dafGrantsSum);
  $("tax-k-daf-grants-sub").textContent =
    matchGrantsSum > 0
      ? `Not deductible · +${fmtUsd(matchGrantsSum)} employer match`
      : "Not deductible (deducted on inflow)";

  $("tax-noncash-badge").hidden = noncashLots.length === 0;

  // Pre-Filing Substantiation Checklist
  const hasTaxYearActivity = contribs.length > 0 || grants.length > 0;
  const hasDeductibleActivity = contribs.length > 0 || directGifts.length > 0;
  const estDateCount = contribs.filter((c) => Boolean(c.date_estimated)).length;
  const missingBasisCount = noncashLots.filter(
    (c) => c.cost_basis_usd === null || c.cost_basis_usd === undefined,
  ).length;
  const cwaRequiredCount = directGifts.filter((g) => Number(g.amount_usd || 0) >= 250).length;
  const missingCwaCount = directGifts.filter((g) => Number(g.amount_usd || 0) >= 250 && !g.cwa_received).length;
  const openIssues = estDateCount + missingBasisCount + missingCwaCount;

  const pill = $("tax-readiness-pill");
  if (!hasTaxYearActivity) {
    pill.className = "tb-badge";
    pill.textContent = "No activity";
  } else if (!hasDeductibleActivity) {
    pill.className = "tb-badge";
    pill.textContent = "No deductible activity";
  } else if (openIssues === 0) {
    pill.className = "tb-badge tb-badge-ok";
    pill.textContent = "CPA-Ready · Reconciled";
  } else {
    pill.className = "tb-badge tb-badge-warm";
    pill.textContent = `${openIssues} item${openIssues === 1 ? "" : "s"} to reconcile`;
  }

  const checks = [
    contribs.length === 0
      ? { status: "na", text: `No DAF contributions recorded in ${activeYr}` }
      : {
          status: estDateCount === 0 ? "ok" : "warn",
          text:
            estDateCount === 0
              ? "All DAF transfer dates confirmed (zero Schwab 01/01/2001 placeholders)"
              : `${estDateCount} DAF lot${estDateCount === 1 ? "" : "s"} had 01/01/2001 placeholder date — pick exact date below`,
        },
    noncashLots.length === 0
      ? { status: "na", text: `No noncash stock transfers in ${activeYr}` }
      : {
          status: missingBasisCount === 0 ? "ok" : "warn",
          text:
            missingBasisCount === 0
              ? "Original cost basis recorded for every noncash stock lot (Form 8283 Sec. A complete)"
              : `${missingBasisCount} stock lot${missingBasisCount === 1 ? "" : "s"} missing original cost basis — enter inline below`,
        },
    cwaRequiredCount === 0
      ? { status: "na", text: `No direct gifts ≥ $250 in ${activeYr}` }
      : {
          status: missingCwaCount === 0 ? "ok" : "warn",
          text:
            missingCwaCount === 0
              ? "All direct gifts ≥ $250 have IRC §170(f)(8) written acknowledgment confirmed"
              : `${missingCwaCount} direct gift${missingCwaCount === 1 ? "" : "s"} ≥ $250 awaiting written acknowledgment confirmation`,
        },
  ];

  const chHost = $("tax-checklist-rows");
  chHost.replaceChildren();
  for (const c of checks) {
    const row = document.createElement("div");
    row.className = "check-row";
    const left = document.createElement("div");
    left.className = "row-inline";
    left.style.flexWrap = "nowrap";
    const dot = document.createElement("span");
    dot.className = `check-dot ${c.status === "ok" ? "dot-ok" : c.status === "warn" ? "dot-warn" : "dot-muted"}`;
    dot.setAttribute("aria-hidden", "true");
    dot.append(tbIcon(c.status === "ok" ? "check" : c.status === "warn" ? "alert" : "info", "sm"));
    const txt = document.createElement("span");
    txt.textContent = c.text;
    left.append(dot, txt);

    const badge = document.createElement("span");
    badge.className =
      c.status === "ok" ? "tb-badge tb-badge-ok" : c.status === "warn" ? "tb-badge tb-badge-warm" : "tb-badge";
    badge.textContent = c.status === "ok" ? "Ready" : c.status === "warn" ? "Needs Input" : "None";
    row.append(left, badge);
    chHost.append(row);
  }

  // Schedule 1: DAF Contributions (Form 8283 Section A order, chronological)
  const lotsBody = $("tax-lots-tbody");
  lotsBody.replaceChildren();
  const sortedContribs = [...contribs].sort((a, b) => String(a.contrib_date).localeCompare(String(b.contrib_date)));

  if (!sortedContribs.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    td.className = "muted";
    td.textContent = `No DAF contributions recorded in ${activeYr}.`;
    tr.append(td);
    lotsBody.append(tr);
  } else {
    for (const lot of sortedContribs) {
      const isNoncash = lot.asset_kind === "stock" || lot.asset_kind === "etf_fund";
      const tr = document.createElement("tr");

      // Transfer Date
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "tnum";
      if (lot.date_estimated) {
        const wrap = document.createElement("div");
        wrap.className = "row-inline tb-no-print";
        wrap.style.flexWrap = "nowrap";
        const dIn = applyNoAutofill(document.createElement("input"));
        dIn.type = "date";
        dIn.value = lot.contrib_date;
        dIn.className = "select-sm inline-date num";
        dIn.setAttribute("aria-label", `Exact transfer date for ${lot.symbol || "lot"}`);
        dIn.addEventListener("change", async () => {
          if (!dIn.value) return;
          try {
            await apiFetch(`/api/contributions/${lot.id}`, {
              method: "PATCH",
              body: { contrib_date: dIn.value, date_estimated: false },
            });
            await appHooks.refreshAll();
          } catch (err) {
            showToast({ message: err.message, tone: "danger" });
          }
        });
        const tag = document.createElement("span");
        tag.className = "tb-badge tb-badge-warm";
        tag.textContent = "Est.";
        wrap.append(dIn, tag);
        const printSpan = document.createElement("span");
        printSpan.className = "tb-print-only";
        printSpan.textContent = `${lot.contrib_date} (Est.)`;
        th.append(wrap, printSpan);
      } else {
        th.textContent = lot.contrib_date;
      }

      // Security
      const tdSec = document.createElement("td");
      tdSec.dataset.label = "Security";
      const secStack = document.createElement("div");
      secStack.className = "cell-stack";
      const symEl = document.createElement("div");
      symEl.className = "strong";
      symEl.textContent = lot.symbol || (lot.asset_kind === "cash" ? "CASH" : "Security");
      const descEl = document.createElement("div");
      descEl.className = "meta-inline";
      descEl.textContent = lot.asset_description || lot.asset_source || lot.asset_kind || "";
      secStack.append(symEl, descEl);
      tdSec.append(secStack);

      // Shares
      const tdSh = document.createElement("td");
      tdSh.dataset.label = "Shares";
      tdSh.className = "num";
      tdSh.textContent =
        lot.shares !== null && lot.shares !== undefined
          ? Number(lot.shares).toLocaleString("en-US", { maximumFractionDigits: 4 })
          : "—";

      // Cost Basis (inline reconciliation)
      const tdBasis = document.createElement("td");
      tdBasis.dataset.label = "Cost Basis";
      tdBasis.className = "num";
      const hasBasis = lot.cost_basis_usd !== null && lot.cost_basis_usd !== undefined;
      if (!isNoncash) {
        const cashM = document.createElement("span");
        cashM.className = "muted";
        cashM.textContent = lot.asset_kind === "cash" ? "Cash transfer" : "—";
        tdBasis.append(cashM);
      } else if (!hasBasis || state.editingTaxBasisIds.has(lot.id)) {
        const bIn = _makeInlineBasisInput(lot);
        bIn.classList.add("tb-no-print");
        const printSpan = document.createElement("span");
        printSpan.className = "tb-print-only muted";
        printSpan.textContent = hasBasis ? fmtExactUsd(lot.cost_basis_usd) : "Pending";
        tdBasis.append(bIn, printSpan);
      } else {
        const bWrap = document.createElement("div");
        bWrap.className = "row-inline";
        bWrap.style.justifyContent = "flex-end";
        const bSpan = document.createElement("span");
        bSpan.textContent = fmtExactUsd(lot.cost_basis_usd);
        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = "btn btn-sm tb-no-print";
        editBtn.textContent = "Edit";
        editBtn.setAttribute("aria-label", `Edit cost basis for ${lot.symbol || "lot"}`);
        editBtn.addEventListener("click", () => {
          state.editingTaxBasisIds.add(lot.id);
          renderTaxSheet();
        });
        bWrap.append(bSpan, editBtn);
        tdBasis.append(bWrap);
      }

      // Fair Market Value
      const tdFmv = document.createElement("td");
      tdFmv.dataset.label = "Fair Market Value";
      tdFmv.className = "num strong";
      tdFmv.textContent = fmtExactUsd(lot.fmv_usd);

      // Gain Avoided
      const tdGain = document.createElement("td");
      tdGain.dataset.label = "Gain Avoided";
      tdGain.className = "num";
      if (!isNoncash) {
        const m = document.createElement("span");
        m.className = "muted";
        m.textContent = "—";
        tdGain.append(m);
      } else if (hasBasis) {
        const g = Math.max(0, Number(lot.fmv_usd || 0) - Number(lot.cost_basis_usd || 0));
        const gSpan = document.createElement("span");
        gSpan.className = "text-ok strong";
        gSpan.textContent = `+${fmtExactUsd(g)}`;
        tdGain.append(gSpan);
      } else {
        const m = document.createElement("span");
        m.className = "muted";
        m.textContent = "Enter basis";
        tdGain.append(m);
      }

      tr.append(th, tdSec, tdSh, tdBasis, tdFmv, tdGain);
      lotsBody.append(tr);
    }
  }

  // Schedule 2: Direct Charitable Gifts (deductible outside DAF)
  const dirBody = $("tax-direct-tbody");
  dirBody.replaceChildren();
  const sortedDirect = [...directGifts].sort((a, b) => String(a.grant_date).localeCompare(String(b.grant_date)));

  if (!sortedDirect.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 5;
    td.className = "muted";
    td.textContent = `No direct charitable gifts recorded in ${activeYr}.`;
    tr.append(td);
    dirBody.append(tr);
  } else {
    for (const g of sortedDirect) {
      const tr = document.createElement("tr");
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "tnum";
      th.textContent = g.grant_date;

      const tdOrg = document.createElement("td");
      tdOrg.dataset.label = "Recipient & EIN";
      const orgTaxStack = document.createElement("div");
      orgTaxStack.className = "cell-stack";
      orgTaxStack.append(createOrgLink(g.org_id, g.org_name));
      const einSub = document.createElement("div");
      einSub.className = "meta-inline tnum";
      einSub.textContent = g.org_ein_formatted ? `EIN ${g.org_ein_formatted}` : "No EIN linked";
      orgTaxStack.append(einSub);
      tdOrg.append(orgTaxStack);

      const tdDes = document.createElement("td");
      tdDes.dataset.label = "Designation";
      tdDes.textContent = g.designation || "General support";

      const tdAmt = document.createElement("td");
      tdAmt.dataset.label = "Amount";
      tdAmt.className = "num strong";
      tdAmt.textContent = fmtExactUsd(g.amount_usd);

      const tdCwa = document.createElement("td");
      tdCwa.dataset.label = "CWA Receipt";
      tdCwa.className = "num";
      const needsCwa = Number(g.amount_usd || 0) >= 250;
      if (needsCwa) {
        const cwaBtn = document.createElement("button");
        cwaBtn.type = "button";
        cwaBtn.className = g.cwa_received ? "btn btn-ok btn-sm tb-no-print" : "btn btn-sm tb-no-print";
        cwaBtn.textContent = g.cwa_received ? "Confirmed" : "Confirm CWA";
        cwaBtn.addEventListener("click", async () => {
          cwaBtn.disabled = true;
          try {
            const nextVal = !g.cwa_received;
            await apiFetch(`/api/grants/${g.id}`, {
              method: "PATCH",
              body: { cwa_received: nextVal },
            });
            await appHooks.refreshAll();
          } catch (err) {
            showToast({ message: err.message, tone: "danger" });
            cwaBtn.disabled = false;
          }
        });
        const printStatus = document.createElement("span");
        printStatus.className = `tb-print-only ${g.cwa_received ? "text-ok strong" : "text-warm strong"}`;
        printStatus.textContent = g.cwa_received ? "Confirmed" : "Pending";
        tdCwa.append(cwaBtn, printStatus);
      } else {
        const under = document.createElement("span");
        under.className = "tb-badge";
        under.textContent = "Under $250";
        tdCwa.append(under);
      }

      tr.append(th, tdOrg, tdDes, tdAmt, tdCwa);
      dirBody.append(tr);
    }
  }
}

export function wireLedgerEvents() {
  if (!_copyCtrl) {
    _copyCtrl = wireCopyButtons($("slates-list"), {
      onError: () => showToast({ message: "Could not copy to clipboard.", tone: "danger" }),
    });
  }
  $("tax-year-select").addEventListener("change", (e) => {
    state.taxYear = e.target.value;
    state.editingTaxBasisIds.clear();
    appHooks.refreshTaxSheet();
  });
  $("tax-print-btn").addEventListener("click", () => {
    const yr = state.taxYear || String(new Date().getFullYear());
    printSection("#tax-sheet-printable", {
      title: `Giving Planner — Tax Year ${yr} Substantiation Worksheet`,
    });
  });
}
