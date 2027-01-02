/* Giving Planner — Charity Dossier Full-Page View (/orgs/<org_id>) */

import { createCardActions, createOverflowButton, renderMarkdown, tbIcon } from "toolbox-ui";
import { fmtCompactUsd, fmtExactUsd, fmtUsd, renderOrg990MiniChart } from "../../charts.js";
import { apiFetch } from "../api.js";
import {
  $,
  computeAuditAverage,
  formatAuditMarkdown,
  formatSettlementLag,
  isModifiedLinkClick,
  safeExternalUrl,
  scheduleUndoableDelete,
  verdictLabel,
  verdictPillClass,
} from "../dom.js";
import { buildFilterHashParams, getDossierStepperContext, switchTab, syncHashState } from "../routing.js";
import { appHooks, state } from "../state.js";
import {
  enrichSingleOrg,
  renderAuditEntryCard,
  renderOrgDocumentsList,
  renderScorecardBlock,
  uploadOrgDocument,
} from "./org_shared.js";

let _dossierLoadSeq = 0;

export function stepOrgDossier(delta) {
  if (!state.selectedOrgId) return;
  const { list, idx } = getDossierStepperContext(state.selectedOrgId);
  if (idx < 0 || list.length <= 1) return;
  const nextIdx = idx + delta;
  if (nextIdx < 0 || nextIdx >= list.length) return;
  openOrgDossier(list[nextIdx].id, { pushHistory: true });
}

export async function openOrgDossier(orgId, { pushHistory = true } = {}) {
  if (!orgId) return;
  const sameOrg = state.selectedOrgId === orgId;
  state.compareViewOpen = false;
  state.selectedOrgId = orgId;
  state.activeOrgId = orgId;
  state.activeTab = "orgs";
  switchTab("orgs", { updateHash: false, clearOrg: false, clearCompare: true });
  syncHashState({ push: pushHistory && !sameOrg });
  const mainPane = $("workspace-main");
  if (mainPane) mainPane.scrollTop = 0;
  await loadAndRenderOrgDossier(orgId);
}

export async function loadAndRenderOrgDossier(orgId) {
  const seq = ++_dossierLoadSeq;
  try {
    const org = await apiFetch(`/api/orgs/${encodeURIComponent(orgId)}`);
    if (seq !== _dossierLoadSeq || state.selectedOrgId !== orgId) return;
    state.selectedOrgDetail = org;
    $("dossier-not-found").hidden = true;
    $("dossier-content").hidden = false;
    renderOrgDossier(org);
  } catch {
    if (seq !== _dossierLoadSeq || state.selectedOrgId !== orgId) return;
    state.selectedOrgDetail = null;
    $("dossier-content").hidden = true;
    $("dossier-not-found").hidden = false;
    document.title = "Organization Not Found — Giving Planner";
  }
}

function renderOrg990Table(container, filings) {
  container.replaceChildren();
  const rows = [...(filings || [])].sort((a, b) => Number(b.tax_year) - Number(a.tax_year));
  if (!rows.length) return;

  const wrap = document.createElement("div");
  wrap.className = "table-wrapper stackable-compact";
  wrap.tabIndex = 0;
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", "IRS Form 990 yearly filings");

  const table = document.createElement("table");
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  /** @type {Array<[string, boolean]>} */
  const filingCols = [
    ["Tax Year", false],
    ["Revenue", true],
    ["Expenses", true],
    ["Net Assets", true],
    ["Reserves", true],
    ["Filing", true],
  ];
  for (const [label, isNum] of filingCols) {
    const thCol = document.createElement("th");
    thCol.scope = "col";
    if (isNum) thCol.className = "num";
    thCol.textContent = label;
    headRow.append(thCol);
  }
  thead.append(headRow);
  table.append(thead);
  const tbody = document.createElement("tbody");

  for (const f of rows) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.scope = "row";
    th.className = "tnum";
    th.textContent = `FY${f.tax_year}`;
    const fSub = document.createElement("div");
    fSub.className = "meta-inline";
    fSub.textContent = `Form ${f.form_type || "990"}`;
    th.append(fSub);

    const tdRev = document.createElement("td");
    tdRev.dataset.label = "Revenue";
    tdRev.className = "num";
    tdRev.textContent = fmtCompactUsd(f.total_revenue_usd);

    const tdExp = document.createElement("td");
    tdExp.dataset.label = "Expenses";
    tdExp.className = "num";
    tdExp.textContent = fmtCompactUsd(f.total_expenses_usd);
    if (Number(f.total_expenses_usd) > 0) {
      const expParts = [];
      if (f.program_expenses_usd !== null && f.program_expenses_usd !== undefined) {
        expParts.push(`${((Number(f.program_expenses_usd) / Number(f.total_expenses_usd)) * 100).toFixed(1)}% prog`);
      }
      if (f.officer_comp_usd !== null && f.officer_comp_usd !== undefined) {
        expParts.push(`${((Number(f.officer_comp_usd) / Number(f.total_expenses_usd)) * 100).toFixed(2)}% comp`);
      }
      if (expParts.length) {
        const pSub = document.createElement("div");
        pSub.className = "meta-inline";
        pSub.textContent = expParts.join(" · ");
        tdExp.append(pSub);
      }
    }

    const tdNet = document.createElement("td");
    tdNet.dataset.label = "Net Assets";
    tdNet.className = "num";
    tdNet.textContent = fmtCompactUsd(f.net_assets_end_usd);

    const tdRes = document.createElement("td");
    tdRes.dataset.label = "Reserves";
    tdRes.className = "num";
    if (f.months_reserves !== null && f.months_reserves !== undefined) {
      tdRes.textContent = `${f.months_reserves} mo`;
      if (Number(f.months_reserves) >= 36) tdRes.classList.add("text-warm", "strong");
    } else {
      tdRes.textContent = "—";
    }

    const tdPdf = document.createElement("td");
    tdPdf.dataset.label = "Filing";
    tdPdf.className = "num";
    const pdfHref = safeExternalUrl(f.pdf_url);
    if (pdfHref) {
      const a = document.createElement("a");
      a.className = "btn btn-sm";
      a.href = pdfHref;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      const pdfLabel = document.createElement("span");
      pdfLabel.textContent = "PDF";
      a.append(pdfLabel, tbIcon("external", "sm"));
      a.setAttribute("aria-label", `Open FY${f.tax_year} Form 990 PDF`);
      tdPdf.append(a);
    } else {
      const dash = document.createElement("span");
      dash.className = "muted";
      dash.textContent = "—";
      tdPdf.append(dash);
    }

    tr.append(th, tdRev, tdExp, tdNet, tdRes, tdPdf);
    tbody.append(tr);
  }

  table.append(tbody);
  wrap.append(table);
  container.append(wrap);
}

function renderOrgGrantsTable(container, org) {
  container.replaceChildren();
  const grants = org.grants || [];
  if (!grants.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No grants recorded to this organization yet.";
    container.append(p);
    return;
  }

  const wrap = document.createElement("div");
  wrap.className = "table-wrapper stackable-compact dossier-grants-wrap";
  wrap.tabIndex = 0;
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", `Grants to ${org.name}`);

  const table = document.createElement("table");
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  /** @type {Array<[string, boolean]>} */
  const grantCols = [
    ["Date", false],
    ["Channel & Notes", false],
    ["Amount", true],
    ["Actions", true],
  ];
  for (const [label, isNum] of grantCols) {
    const thCol = document.createElement("th");
    thCol.scope = "col";
    if (isNum) thCol.className = "num";
    thCol.textContent = label;
    headRow.append(thCol);
  }
  thead.append(headRow);
  table.append(thead);
  const tbody = document.createElement("tbody");

  for (const g of grants) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.scope = "row";
    th.className = "tnum";
    const dtDiv = document.createElement("div");
    dtDiv.textContent = g.grant_date;
    th.append(dtDiv);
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

    const tdInfo = document.createElement("td");
    tdInfo.dataset.label = "Channel";
    const chLbl = { daf: "DAF", direct: "Direct", employer_match: "Match" }[g.channel] || g.channel;
    const chWrap = document.createElement("div");
    chWrap.className = "grant-status-wrap";
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.textContent = chLbl;
    chWrap.append(badge);
    if (g.is_recurring) {
      const recBadge = document.createElement("span");
      recBadge.className = "tb-badge tb-badge-accent";
      recBadge.textContent = "Recurring";
      chWrap.append(recBadge);
    }
    tdInfo.append(chWrap);
    const notes = [g.designation, g.memo].filter(Boolean).join(" · ");
    if (notes) {
      const m = document.createElement("div");
      m.className = "meta-inline";
      m.textContent = notes;
      tdInfo.append(m);
    }

    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Amount";
    tdAmt.className = "num strong";
    tdAmt.textContent = fmtExactUsd(g.amount_usd);

    const handleDeleteGrant = () => {
      const orgGrantsSnap = [...(org.grants || [])];
      const allGrantsSnap = [...state.grants];
      scheduleUndoableDelete(`grant:${g.id}`, {
        label: `${fmtUsd(g.amount_usd)} grant to ${org.name}`,
        url: `/api/grants/${g.id}`,
        onOptimisticRemove: () => {
          org.grants = (org.grants || []).filter((x) => x.id !== g.id);
          if (state.selectedOrgDetail && state.selectedOrgDetail.id === org.id) {
            state.selectedOrgDetail.grants = org.grants;
          }
          state.grants = state.grants.filter((x) => x.id !== g.id);
          renderOrgGrantsTable(container, org);
        },
        onRestore: () => {
          org.grants = orgGrantsSnap;
          if (state.selectedOrgDetail && state.selectedOrgDetail.id === org.id) {
            state.selectedOrgDetail.grants = orgGrantsSnap;
          }
          state.grants = allGrantsSnap;
          renderOrgGrantsTable(container, org);
        },
      });
    };

    /** @type {import("toolbox-ui").ActionMenuItem[]} */
    const grantMenuItems = [
      {
        label: "Edit",
        icon: "edit",
        onSelect: () => appHooks.openGrantModal({ ...g, org_name: org.name }),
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
        ariaLabel: `Edit ${g.grant_date} grant`,
        onClick: () => appHooks.openGrantModal({ ...g, org_name: org.name }),
      },
      {
        icon: "trash",
        variant: "danger",
        ariaLabel: `Delete ${g.grant_date} grant to ${org.name}`,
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
        ariaLabel: `Actions for ${g.grant_date} grant to ${org.name}`,
        title: "Grant actions",
        className: "table-row-more-desktop",
      }),
      createCardActions({
        primary: grantCardPrimary,
        ariaLabel: `Actions for ${g.grant_date} grant to ${org.name}`,
        className: "table-row-actions-mobile",
      }),
    );

    tr.append(th, tdInfo, tdAmt, tdAct);
    tbody.append(tr);
  }

  table.append(tbody);
  wrap.append(table);
  container.append(wrap);
}

export function renderOrgDossier(org) {
  const ovOrg = (state.overview?.organizations || []).find((o) => o.id === org.id) || {};
  const merged = { ...ovOrg, ...org };
  document.title = `${merged.name} — Giving Planner`;

  // Stepper & quick-jump select (preserve progressive-enhancement .dossier-jump-trigger)
  const { list, idx, scopeLabel } = getDossierStepperContext(merged.id);
  const jumpSel = $("dossier-org-jump");
  const jumpTrigger = jumpSel.querySelector(".dossier-jump-trigger");
  let selectedLabel = "";
  const nextOptions = list.map((o) => {
    const vTxt = verdictLabel(o.verdict);
    const scTxt = o.avg_score !== null && o.avg_score !== undefined ? ` ${o.avg_score.toFixed(1)}/5` : "";
    const label = `${o.name} — ${vTxt}${scTxt}`;
    if (o.id === merged.id) selectedLabel = label;
    return new Option(label, o.id);
  });
  if (jumpTrigger) {
    for (const child of Array.from(jumpSel.children)) {
      if (child !== jumpTrigger) child.remove();
    }
    jumpSel.append(...nextOptions);
  } else {
    jumpSel.replaceChildren(...nextOptions);
  }
  if (idx >= 0) jumpSel.value = merged.id;
  jumpSel.title = selectedLabel;
  $("dossier-prev-btn").disabled = idx <= 0;
  $("dossier-next-btn").disabled = idx < 0 || idx >= list.length - 1;
  $("dossier-position-label").textContent =
    idx >= 0 ? `${idx + 1} of ${list.length}${scopeLabel ? ` · ${scopeLabel}` : ""}` : "";

  const backHref = `/${buildFilterHashParams({ includeTab: true }) ? `#${buildFilterHashParams({ includeTab: true })}` : "#tab=orgs"}`;
  $("dossier-back-btn").href = backHref;
  $("dossier-not-found-back").href = backHref;

  // Hero Header
  $("dossier-org-name").textContent = merged.name;
  const vPill = $("dossier-verdict-pill");
  vPill.className = `pill ${verdictPillClass(merged.verdict)}`;
  vPill.textContent = verdictLabel(merged.verdict);

  const avgScore = merged.avg_score ?? computeAuditAverage(merged.latest_audit);
  const sPill = $("dossier-score-pill");
  if (avgScore !== null && avgScore !== undefined) {
    sPill.textContent = `${Number(avgScore).toFixed(1)} / 5`;
    sPill.hidden = false;
  } else {
    sPill.hidden = true;
  }

  // Meta line: cause swatch, status, EIN + ProPublica link, city/state, NTEE, website
  const metaLine = $("dossier-meta-line");
  metaLine.replaceChildren();
  if (merged.cause_name) {
    const causeBtn = document.createElement("button");
    causeBtn.type = "button";
    causeBtn.className = "badge";
    causeBtn.style.cursor = "pointer";
    causeBtn.title = `Filter organizations in ${merged.cause_name}`;
    const wrap = document.createElement("span");
    wrap.className = "swatch-label";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = merged.cause_color || "var(--accent)";
    sw.style.marginTop = "0.14rem";
    const sp = document.createElement("span");
    sp.textContent = merged.cause_name;
    wrap.append(sw, sp);
    causeBtn.append(wrap);
    causeBtn.addEventListener("click", () => {
      state.orgCauseFilter = merged.cause_bucket_id || "";
      $("org-cause-filter").value = state.orgCauseFilter;
      switchTab("orgs", { pushHistory: true });
      appHooks.renderOrgsTable();
    });
    metaLine.append(causeBtn);
  }
  if (merged.status) {
    const st = document.createElement("span");
    st.className = "badge";
    st.textContent = merged.status.charAt(0).toUpperCase() + merged.status.slice(1);
    metaLine.append(st);
  }
  const loc = [merged.city, merged.state].filter(Boolean).join(", ");
  const metaBits = [
    merged.ein_formatted ? `EIN ${merged.ein_formatted}` : "No EIN linked",
    loc,
    merged.ntee_code ? `NTEE ${merged.ntee_code}` : "",
  ].filter(Boolean);
  const bitsSpan = document.createElement("span");
  bitsSpan.className = "num";
  bitsSpan.textContent = metaBits.join(" · ");
  metaLine.append(bitsSpan);

  if (merged.ein) {
    const ppLink = document.createElement("a");
    ppLink.className = "inline-icon-link";
    ppLink.href = `https://projects.propublica.org/nonprofits/organizations/${encodeURIComponent(merged.ein)}`;
    ppLink.target = "_blank";
    ppLink.rel = "noopener noreferrer";
    const ppLabel = document.createElement("span");
    ppLabel.textContent = "ProPublica 990";
    ppLink.append(ppLabel, tbIcon("external", "sm"));
    metaLine.append(ppLink);
  }
  const webHref = safeExternalUrl(merged.website);
  if (webHref) {
    const wLink = document.createElement("a");
    wLink.className = "inline-icon-link";
    wLink.href = webHref;
    wLink.target = "_blank";
    wLink.rel = "noopener noreferrer";
    const wLabel = document.createElement("span");
    wLabel.textContent = "Website";
    wLink.append(wLabel, tbIcon("external", "sm"));
    metaLine.append(wLink);
  }

  // Radar Flags (omit redundant "Verdict: ..." since the verdict pill sits right in the hero title)
  const flagsRow = $("dossier-flags-row");
  flagsRow.replaceChildren();
  const flags = (merged.flags || []).filter((fl) => !/^verdict:/i.test(String(fl).trim()));
  if (flags.length) {
    flagsRow.hidden = false;
    for (const fl of flags) {
      const fp = document.createElement("span");
      fp.className = `pill ${/trim|sunset|overdue/i.test(fl) ? "pill-danger" : "pill-warn"}`;
      fp.textContent = fl;
      flagsRow.append(fp);
    }
  } else {
    flagsRow.hidden = true;
  }

  const revMeta = $("dossier-reviewed-meta");
  if (merged.latest_audit) {
    revMeta.textContent = `Audited ${merged.latest_audit.reviewed_at} · by ${merged.latest_audit.created_by}`;
  } else if (merged.last_reviewed_at) {
    revMeta.textContent = `Reviewed ${merged.last_reviewed_at}`;
  } else {
    revMeta.textContent = "Not audited yet";
  }

  // Hero KPI strip
  const kpiHost = $("dossier-kpi-grid");
  kpiHost.replaceChildren();
  const grants = merged.grants || [];
  const allTimeUsd = merged.all_time_granted_usd ?? grants.reduce((s, g) => s + Number(g.amount_usd || 0), 0);
  const trailing12m = merged.trailing_12m_usd ?? 0;
  const f990 = merged.latest_990;
  const progPct =
    merged.program_expense_pct ??
    (f990 && f990.program_expenses_usd != null && Number(f990.total_expenses_usd) > 0
      ? Number(((Number(f990.program_expenses_usd) / Number(f990.total_expenses_usd)) * 100).toFixed(1))
      : null);
  const offPct =
    merged.officer_comp_pct ??
    (f990 && f990.officer_comp_usd != null && Number(f990.total_expenses_usd) > 0
      ? Number(((Number(f990.officer_comp_usd) / Number(f990.total_expenses_usd)) * 100).toFixed(2))
      : null);

  const dossierKpis = [
    {
      label: "Your Giving (12M)",
      value: fmtUsd(trailing12m),
      sub: `All-time ${fmtUsd(allTimeUsd)} · ${grants.length} grant${grants.length === 1 ? "" : "s"}`,
    },
    {
      label: "Cadence",
      value: merged.cadence_label || (grants.length ? `${grants.length} grant(s)` : "None yet"),
      sub: merged.last_grant_date ? `Last grant ${merged.last_grant_date}` : "No grants logged",
    },
    {
      label: f990 ? `FY${f990.tax_year} Scale` : "Form 990 Scale",
      value: f990 ? fmtCompactUsd(f990.total_expenses_usd) : "—",
      sub: f990
        ? `Rev ${fmtCompactUsd(f990.total_revenue_usd)} · Net Assets ${fmtCompactUsd(f990.net_assets_end_usd)}`
        : "Click Fetch 990 below",
    },
    {
      label: "Reserve Runway",
      value: f990 && f990.months_reserves != null ? `${f990.months_reserves} mo` : "—",
      sub:
        [
          progPct != null ? `${progPct}% program` : "",
          offPct != null ? `${offPct}% officer comp` : "",
        ]
          .filter(Boolean)
          .join(" · ") || (f990 ? `Form ${f990.form_type}` : "No 990 synced"),
    },
  ];

  for (const c of dossierKpis) {
    const el = document.createElement("div");
    el.className = "kpi-card";
    const lbl = document.createElement("div");
    lbl.className = "kpi-label";
    lbl.textContent = c.label;
    const val = document.createElement("div");
    val.className = "kpi-value num";
    val.textContent = c.value;
    const sub = document.createElement("div");
    sub.className = "kpi-sub";
    sub.textContent = c.sub;
    el.append(lbl, val, sub);
    kpiHost.append(el);
  }

  // Primary Effectiveness Analysis & Scorecard
  const la = merged.latest_audit;
  const scorecardHost = $("dossier-scorecard-host");
  const analysisBody = $("dossier-analysis-body");
  const histHost = $("dossier-audit-history-host");
  const analysisSub = $("dossier-analysis-sub");

  scorecardHost.replaceChildren();
  analysisBody.replaceChildren();
  histHost.replaceChildren();

  if (la) {
    const auditCount = (merged.audits || []).length;
    analysisSub.textContent = `Latest audit ${la.reviewed_at} by ${la.created_by}${auditCount > 1 ? ` · ${auditCount} audits recorded` : ""}`;
    renderScorecardBlock(scorecardHost, la);

    const formatted = formatAuditMarkdown(la.rationale_md || merged.summary_notes || "");
    if (formatted) {
      renderMarkdown(analysisBody, formatted);
    } else {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent =
        "Scorecard saved with no written notes.";
      analysisBody.append(p);
    }

    const priorAudits = (merged.audits || []).slice(1);
    if (priorAudits.length) {
      const det = document.createElement("details");
      det.className = "audit-history-details";
      const sum = document.createElement("summary");
      sum.textContent = `Previous Audits (${priorAudits.length})`;
      const stack = document.createElement("div");
      stack.className = "audit-history-stack";
      for (const a of priorAudits) {
        stack.append(renderAuditEntryCard(a, { showScores: true }));
      }
      det.append(sum, stack);
      histHost.append(det);
    }
  } else {
    analysisSub.textContent = "No 5-axis effectiveness audit saved yet.";
    if (merged.summary_notes) {
      renderMarkdown(analysisBody, formatAuditMarkdown(merged.summary_notes));
    }
    const callout = document.createElement("div");
    callout.className = "audit-empty-callout";
    const msg = document.createElement("div");
    const msgTitle = document.createElement("strong");
    msgTitle.textContent = "No effectiveness audit yet";
    const msgSub = document.createElement("div");
    msgSub.className = "meta-inline";
    msgSub.textContent =
      "Run an AI audit or record a 5-axis scorecard manually.";
    msg.append(msgTitle, msgSub);
    const acts = document.createElement("div");
    acts.className = "row-inline";
    const aiBtn = document.createElement("button");
    aiBtn.type = "button";
    aiBtn.className = "btn btn-ai btn-sm";
    const aiLbl = document.createElement("span");
    aiLbl.textContent = "Audit";
    aiBtn.append(tbIcon("robot"), aiLbl);
    aiBtn.addEventListener("click", () => appHooks.promptOrgAiAudit(merged));
    const manBtn = document.createElement("button");
    manBtn.type = "button";
    manBtn.className = "btn btn-sm";
    manBtn.textContent = "Record Manual Audit";
    manBtn.addEventListener("click", () => appHooks.openOrgModal(merged.id, { tab: "scorecard" }));
    acts.append(aiBtn, manBtn);
    callout.append(msg, acts);
    scorecardHost.append(callout);
  }

  // Form 990 History
  const pdfLink = $("dossier-990-pdf-link");
  const enrichBtn = $("dossier-enrich-990-btn");
  enrichBtn.textContent = f990 ? "Refresh 990" : "Fetch 990";
  if (f990) {
    const parts = [
      `FY${f990.tax_year} Form ${f990.form_type}`,
      `Rev ${fmtCompactUsd(f990.total_revenue_usd)}`,
      `Exp ${fmtCompactUsd(f990.total_expenses_usd)}`,
      `Net Assets ${fmtCompactUsd(f990.net_assets_end_usd)}`,
    ];
    if (f990.months_reserves !== null && f990.months_reserves !== undefined) {
      parts.push(`${f990.months_reserves} mo reserves`);
    }
    $("dossier-990-summary").textContent = parts.join(" · ");
    const pdfHref = safeExternalUrl(f990.pdf_url);
    if (pdfHref) {
      pdfLink.href = pdfHref;
      pdfLink.hidden = false;
    } else {
      pdfLink.hidden = true;
    }
  } else {
    $("dossier-990-summary").textContent = "Not synced yet. Fetch 990 data or link an EIN.";
    pdfLink.hidden = true;
  }
  renderOrg990MiniChart($("dossier-990-chart-host"), merged.filings_990 || []);
  renderOrg990Table($("dossier-990-table-host"), merged.filings_990 || []);

  // Grant History
  $("dossier-grants-sub").textContent = grants.length
    ? `${grants.length} grant${grants.length === 1 ? "" : "s"} · ${fmtUsd(allTimeUsd)} all-time`
    : "No grants logged yet";
  renderOrgGrantsTable($("dossier-grants-host"), merged);

  // Uploaded PDFs
  renderOrgDocumentsList($("dossier-docs-list"), merged, {
    onAfterDelete: async () => {
      await loadAndRenderOrgDossier(merged.id);
    },
  });
}

export function wireDossierEvents() {
  const wireBackToOrgs = (el) => {
    el.addEventListener("click", (e) => {
      if (isModifiedLinkClick(e)) return;
      e.preventDefault();
      switchTab("orgs", { pushHistory: true });
    });
  };
  wireBackToOrgs($("dossier-back-btn"));
  wireBackToOrgs($("dossier-not-found-back"));

  $("dossier-prev-btn").addEventListener("click", () => stepOrgDossier(-1));
  $("dossier-next-btn").addEventListener("click", () => stepOrgDossier(1));
  $("dossier-org-jump").addEventListener("change", (e) => {
    if (e.target.value) openOrgDossier(e.target.value, { pushHistory: true });
  });
  $("dossier-edit-profile-btn").addEventListener("click", () => {
    if (state.selectedOrgId) appHooks.openOrgModal(state.selectedOrgId, { tab: "profile" });
  });
  $("dossier-ai-audit-btn").addEventListener("click", () => {
    const org =
      state.selectedOrgDetail || (state.overview?.organizations || []).find((o) => o.id === state.selectedOrgId);
    if (org) appHooks.promptOrgAiAudit(org);
  });
  $("dossier-record-audit-btn").addEventListener("click", () => {
    if (state.selectedOrgId) appHooks.openOrgModal(state.selectedOrgId, { tab: "scorecard" });
  });
  $("dossier-enrich-990-btn").addEventListener("click", () => {
    if (!state.selectedOrgId) return;
    const has990 = Boolean(state.selectedOrgDetail?.latest_990);
    enrichSingleOrg(state.selectedOrgId, $("dossier-enrich-990-btn"), "", { forceRefresh: has990 });
  });
  $("dossier-add-grant-btn").addEventListener("click", () => {
    const org =
      state.selectedOrgDetail || (state.overview?.organizations || []).find((o) => o.id === state.selectedOrgId);
    appHooks.openGrantModal(null, { defaultOrgName: org?.name || "" });
  });
  $("dossier-doc-file-input").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (file && state.selectedOrgId) {
      await uploadOrgDocument(state.selectedOrgId, file);
    }
    e.target.value = "";
  });
}
