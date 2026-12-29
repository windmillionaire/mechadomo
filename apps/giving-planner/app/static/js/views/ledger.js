/* Giving Planner — Grants, DAF Contributions, Checkpoints Ledger & Grant Slates */

import { preserveViewportState, tbIcon } from "toolbox-ui";
import { fmtExactUsd, fmtUsd } from "../../charts.js";
import { apiFetch } from "../api.js";
import { $, applyNoAutofill, confirmAction, scheduleUndoableDelete, showToast } from "../dom.js";
import { createOrgLink } from "../routing.js";
import { appHooks, state } from "../state.js";

function _renderLedgerTablesInner() {
  const q = state.ledgerSearch.trim().toLowerCase();

  // Grants Ledger
  const gBody = $("grants-tbody");
  gBody.replaceChildren();
  const filteredGrants = state.grants.filter((g) => {
    if (!q) return true;
    return `${g.org_name} ${g.cause_name || ""} ${g.designation || ""} ${g.memo || ""} ${g.grant_date}`
      .toLowerCase()
      .includes(q);
  });

  if (!filteredGrants.length) {
    const tr = document.createElement("tr");
    const tdEmpty = document.createElement("td");
    tdEmpty.colSpan = 6;
    tdEmpty.className = "muted";
    tdEmpty.textContent = 'No grants recorded yet. Drop your Schwab Grant History CSV above or click "+ Grant".';
    tr.append(tdEmpty);
    gBody.append(tr);
  } else {
    for (const g of filteredGrants.slice(0, 250)) {
      const tr = document.createElement("tr");
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "num";
      th.textContent = g.grant_date;

      const tdOrg = document.createElement("td");
      tdOrg.dataset.label = "Organization";
      tdOrg.append(createOrgLink(g.org_id, g.org_name));
      if (g.designation || g.memo) {
        const m = document.createElement("div");
        m.className = "meta-inline";
        m.textContent = [g.designation, g.memo].filter(Boolean).join(" · ");
        tdOrg.append(m);
      }

      const tdCause = document.createElement("td");
      tdCause.dataset.label = "Cause";
      tdCause.textContent = g.cause_name || "Unassigned";

      const tdCh = document.createElement("td");
      tdCh.dataset.label = "Channel";
      const chLbl = { daf: "DAF", direct: "Direct", employer_match: "Match" }[g.channel] || g.channel;
      const stLbl = g.status ? g.status.charAt(0).toUpperCase() + g.status.slice(1) : "Approved";
      const chBadge = document.createElement("span");
      chBadge.className = "badge";
      chBadge.textContent = chLbl || "";
      const stSpan = document.createElement("span");
      stSpan.className = "meta-inline";
      stSpan.textContent = stLbl;
      tdCh.append(chBadge, " ", stSpan);

      const tdAmt = document.createElement("td");
      tdAmt.dataset.label = "Amount";
      tdAmt.className = "num strong";
      tdAmt.textContent = fmtExactUsd(g.amount_usd);

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "num";
      const acts = document.createElement("div");
      acts.className = "row-actions";
      const edBtn = document.createElement("button");
      edBtn.type = "button";
      edBtn.className = "btn btn-sm";
      edBtn.textContent = "Edit";
      edBtn.addEventListener("click", () => appHooks.openGrantModal(g));
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
      delBtn.setAttribute("aria-label", `Delete grant to ${g.org_name}`);
      delBtn.append(tbIcon("close"));
      delBtn.addEventListener("click", () => {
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
      });
      acts.append(edBtn, delBtn);
      tdAct.append(acts);

      tr.append(th, tdOrg, tdCause, tdCh, tdAmt, tdAct);
      gBody.append(tr);
    }
  }

  // Contributions Ledger
  const cBody = $("contributions-tbody");
  cBody.replaceChildren();
  const filteredContribs = state.contributions.filter((c) => {
    if (!q) return true;
    return `${c.symbol || ""} ${c.asset_description || ""} ${c.contrib_date} ${c.memo || ""}`
      .toLowerCase()
      .includes(q);
  });

  if (!filteredContribs.length) {
    const tr = document.createElement("tr");
    const tdEmpty = document.createElement("td");
    tdEmpty.colSpan = 6;
    tdEmpty.className = "muted";
    tdEmpty.textContent =
      'No DAF contributions logged yet. Drop your Schwab Contribution History CSV above or click "+ DAF Transfer".';
    tr.append(tdEmpty);
    cBody.append(tr);
  } else {
    for (const c of filteredContribs) {
      const tr = document.createElement("tr");
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "num";
      if (c.date_estimated) {
        const wrap = document.createElement("div");
        wrap.className = "row-inline";
        wrap.style.flexWrap = "nowrap";
        const dIn = applyNoAutofill(document.createElement("input"));
        dIn.type = "date";
        dIn.className = "select-sm num";
        dIn.value = c.contrib_date;
        dIn.setAttribute("aria-label", `Set exact transfer date for ${c.symbol || "contribution"}`);
        dIn.title = "Schwab exported 01/01/2001 placeholder date — pick exact date to save immediately";
        dIn.addEventListener("change", async () => {
          if (!dIn.value) return;
          await apiFetch(`/api/contributions/${c.id}`, {
            method: "PATCH",
            body: { contrib_date: dIn.value, date_estimated: false },
          });
          showToast({ message: `Updated contribution date to ${dIn.value}.` });
          await appHooks.refreshAll();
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
      const symDiv = document.createElement("div");
      symDiv.className = "strong";
      symDiv.textContent = sym;
      const descDiv = document.createElement("div");
      descDiv.className = "meta-inline";
      descDiv.textContent = c.asset_description || c.asset_source || c.asset_kind || "";
      tdAsset.append(symDiv, descDiv);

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
      if (c.cost_basis_usd !== null && c.cost_basis_usd !== undefined) {
        const bDiv = document.createElement("div");
        bDiv.textContent = `${fmtUsd(c.cost_basis_usd)} basis`;
        const gDiv = document.createElement("div");
        gDiv.className = "meta-inline text-ok";
        gDiv.textContent = `+${fmtUsd(c.avoided_gain_usd)} avoided`;
        tdBasis.append(bDiv, gDiv);
      } else {
        const noBasis = document.createElement("span");
        noBasis.className = "muted";
        noBasis.textContent = "Basis not set";
        tdBasis.append(noBasis);
      }

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "num";
      const acts = document.createElement("div");
      acts.className = "row-actions";
      const edBtn = document.createElement("button");
      edBtn.type = "button";
      edBtn.className = "btn btn-sm";
      edBtn.textContent = "Edit";
      edBtn.addEventListener("click", () => appHooks.openContribModal(c));
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
      delBtn.setAttribute("aria-label", "Delete contribution");
      delBtn.append(tbIcon("close"));
      delBtn.addEventListener("click", () => {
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
      });
      acts.append(edBtn, delBtn);
      tdAct.append(acts);

      tr.append(th, tdAsset, tdSh, tdFmv, tdBasis, tdAct);
      cBody.append(tr);
    }
  }

  // DAF Checkpoints Ledger
  const ckBody = $("checkpoints-tbody");
  ckBody.replaceChildren();
  const ckpts = state.overview?.checkpoints || [];
  if (!ckpts.length) {
    const tr = document.createElement("tr");
    const tdEmpty = document.createElement("td");
    tdEmpty.colSpan = 5;
    tdEmpty.className = "muted";
    tdEmpty.textContent = 'No balance snapshots yet. Drop a Schwab DAF Positions CSV or click "+ Balance".';
    tr.append(tdEmpty);
    ckBody.append(tr);
  } else {
    for (const ck of ckpts) {
      const tr = document.createElement("tr");
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "num";
      th.textContent = ck.as_of_date;

      const tdSrc = document.createElement("td");
      tdSrc.dataset.label = "Source";
      const srcBadge = document.createElement("span");
      srcBadge.className = "badge";
      srcBadge.textContent = ck.source === "csv" ? "Positions CSV" : "Manual";
      tdSrc.append(srcBadge);

      const tdNote = document.createElement("td");
      tdNote.dataset.label = "Holdings";
      const hSummary = (ck.holdings || []).map((h) => `${h.symbol}: ${fmtUsd(h.market_value_usd)}`).join(" · ");
      tdNote.textContent = hSummary || ck.notes || "—";

      const tdBal = document.createElement("td");
      tdBal.dataset.label = "Balance";
      tdBal.className = "num strong";
      tdBal.textContent = fmtExactUsd(ck.balance_usd);

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "num";
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
      delBtn.setAttribute("aria-label", "Delete balance checkpoint");
      delBtn.append(tbIcon("close"));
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

export function renderSlates() {
  const host = $("slates-list");
  host.replaceChildren();
  const slates = state.overview?.slates || [];
  if (!slates.length) {
    const div = document.createElement("div");
    div.className = "card";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent =
      'No Grant Slates yet. Click "+ New Grant Slate" or ask the AI Giving Advisor to draft a balanced DAF grant batch.';
    div.append(p);
    host.append(div);
    return;
  }

  for (const s of slates) {
    const card = document.createElement("div");
    card.className = "slate-card";

    const head = document.createElement("div");
    head.className = "card-head";
    const left = document.createElement("div");
    const titleRow = document.createElement("div");
    titleRow.className = "row-inline";
    const titleStrong = document.createElement("strong");
    titleStrong.textContent = s.title || "";
    const statusPill = document.createElement("span");
    statusPill.className = `pill ${s.status === "executed" ? "pill-ok" : "pill-accent"}`;
    statusPill.textContent = s.status === "executed" ? "Executed" : "Draft";
    const amtPill = document.createElement("span");
    amtPill.className = "pill pill-muted num";
    amtPill.textContent = `${fmtUsd(s.total_planned_usd)} planned${s.target_budget_usd ? ` / ${fmtUsd(s.target_budget_usd)} budget` : ""}`;
    titleRow.append(titleStrong, statusPill, amtPill);
    left.append(titleRow);
    if (s.notes) {
      const notesDiv = document.createElement("div");
      notesDiv.className = "meta-inline";
      notesDiv.textContent = s.notes;
      left.append(notesDiv);
    }
    const acts = document.createElement("div");
    acts.className = "row-inline";
    if (s.status !== "executed") {
      const execBtn = document.createElement("button");
      execBtn.type = "button";
      execBtn.className = "btn btn-primary btn-sm";
      execBtn.textContent = "Record All as Grants";
      execBtn.addEventListener("click", async () => {
        const ok = await confirmAction({
          title: "Record Slate as Grants",
          message: `Record all remaining items in "${s.title}" (${fmtUsd(s.total_planned_usd)}) into your Grants Ledger?`,
          confirmLabel: "Record Grants",
          danger: false,
        });
        if (!ok) return;
        await apiFetch(`/api/slates/${s.id}/execute`, { method: "POST", body: { channel: "daf" } });
        showToast({ message: `Recorded grants from "${s.title}".` });
        await appHooks.refreshAll();
      });
      const edBtn = document.createElement("button");
      edBtn.type = "button";
      edBtn.className = "btn btn-sm";
      edBtn.textContent = "Edit";
      edBtn.addEventListener("click", () => appHooks.openSlateModal(s));
      acts.append(edBtn, execBtn);
    }
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
    delBtn.setAttribute("aria-label", `Delete slate ${s.title}`);
    delBtn.append(tbIcon("close"));
    delBtn.addEventListener("click", async () => {
      const ok = await confirmAction({
        title: "Delete Grant Slate",
        message: `Delete grant slate "${s.title}"? (Already recorded grants remain in your ledger.)`,
        confirmLabel: "Delete",
      });
      if (!ok) return;
      await apiFetch(`/api/slates/${s.id}`, { method: "DELETE" });
      await appHooks.refreshAll();
    });
    acts.append(delBtn);
    head.append(left, acts);
    card.append(head);

    if (s.items?.length) {
      const ul = document.createElement("div");
      ul.style.cssText = "display:flex;flex-direction:column;gap:0.35rem;";
      for (const it of s.items) {
        const row = document.createElement("div");
        row.className = "holding-row";
        const info = document.createElement("div");
        if (it.org_id) {
          info.append(createOrgLink(it.org_id, it.org_name));
        } else {
          const sp = document.createElement("span");
          sp.className = "strong";
          sp.textContent = it.org_name;
          info.append(sp);
        }
        if (it.cause_name) {
          const cs = document.createElement("span");
          cs.className = "meta-inline";
          cs.textContent = ` · ${it.cause_name}`;
          info.append(cs);
        }
        if (it.rationale) {
          const rt = document.createElement("div");
          rt.className = "meta-inline";
          rt.textContent = it.rationale;
          info.append(rt);
        }
        const right = document.createElement("div");
        right.className = "row-inline num";
        if (it.submitted_grant_id) {
          const rec = document.createElement("span");
          rec.className = "pill pill-ok";
          rec.textContent = "Recorded";
          right.append(rec);
        }
        const amtEl = document.createElement("strong");
        amtEl.textContent = fmtUsd(it.amount_usd);
        right.append(amtEl);
        row.append(info, right);
        ul.append(row);
      }
      card.append(ul);
    }
    host.append(card);
  }
}
