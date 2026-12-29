/* Giving Planner — Organizations Roster Table & Toolbar Controls */

import { preserveViewportState, tbIcon } from "toolbox-ui";
import { fmtCompactUsd, fmtUsd } from "../../charts.js";
import { apiFetch } from "../api.js";
import { $, showToast, verdictLabel, verdictPillClass } from "../dom.js";
import { createOrgLink, getFilteredOrgs } from "../routing.js";
import { appHooks, state } from "../state.js";
import { enrichSingleOrg } from "./org_shared.js";

function _renderOrgsTableInner() {
  const tbody = $("orgs-tbody");
  tbody.replaceChildren();
  const orgs = state.overview?.organizations || [];
  const unassignedCount = orgs.filter((o) => !o.cause_bucket_id && o.status !== "sunset").length;
  const autoAssignBtn = $("auto-assign-causes-btn");
  if (autoAssignBtn) {
    autoAssignBtn.hidden = unassignedCount === 0;
    const lbl = autoAssignBtn.querySelector("span");
    const nextText = `Auto-Assign ${unassignedCount} Causes`;
    if (lbl) lbl.textContent = nextText;
    else {
      autoAssignBtn.replaceChildren(
        tbIcon("robot"),
        Object.assign(document.createElement("span"), { textContent: nextText }),
      );
    }
  }
  const filtered = getFilteredOrgs();

  if (!filtered.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 7;
    td.className = "muted";
    td.textContent = orgs.length
      ? "No organizations match the current filter."
      : "No organizations yet. Import your Schwab Grant History CSV or add one manually.";
    tr.append(td);
    tbody.append(tr);
    return;
  }

  for (const o of filtered) {
    const tr = document.createElement("tr");

    // Th: Organization (real /orgs/<id> URL link — supports Cmd/middle-click in new tab)
    const th = document.createElement("th");
    th.scope = "row";
    const nmLink = createOrgLink(o.id, o.name);
    const sub = document.createElement("div");
    sub.className = "meta-inline num";
    const loc = [o.city, o.state].filter(Boolean).join(", ");
    sub.textContent = [o.ein_formatted ? `EIN ${o.ein_formatted}` : "No EIN", loc].filter(Boolean).join(" · ");
    th.append(nmLink, sub);

    // Cause
    const tdCause = document.createElement("td");
    tdCause.dataset.label = "Cause";
    if (o.cause_name) {
      const wrap = document.createElement("span");
      wrap.className = "swatch-label";
      const sw = document.createElement("span");
      sw.className = "swatch";
      sw.style.background = o.cause_color || "var(--accent)";
      const sp = document.createElement("span");
      sp.textContent = o.cause_name;
      wrap.append(sw, sp);
      tdCause.append(wrap);
    } else {
      const un = document.createElement("span");
      un.className = "muted";
      un.textContent = "Unassigned";
      tdCause.append(un);
    }

    // Trailing 12M
    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Trailing 12M";
    tdAmt.className = "num";
    const aMain = document.createElement("div");
    aMain.className = "strong";
    aMain.textContent = fmtUsd(o.trailing_12m_usd);
    const aSub = document.createElement("div");
    aSub.className = "meta-inline";
    aSub.textContent = `All-time ${fmtUsd(o.all_time_granted_usd)}`;
    tdAmt.append(aMain, aSub);

    // Cadence
    const tdCad = document.createElement("td");
    tdCad.dataset.label = "Cadence";
    const cadMain = document.createElement("div");
    cadMain.textContent = o.cadence_label || "—";
    const cadSub = document.createElement("div");
    cadSub.className = "meta-inline num";
    cadSub.textContent = o.last_grant_date ? `Last ${o.last_grant_date}` : "No grants yet";
    tdCad.append(cadMain, cadSub);

    // 990 Snapshot
    const td990 = document.createElement("td");
    td990.dataset.label = "Form 990";
    if (o.latest_990) {
      const f = o.latest_990;
      const line1 = document.createElement("div");
      line1.className = "num";
      line1.textContent = `FY${f.tax_year}: ${fmtCompactUsd(f.total_revenue_usd)} rev`;
      const line2 = document.createElement("div");
      line2.className = "meta-inline num";
      const parts = [];
      if (f.months_reserves !== null && f.months_reserves !== undefined) {
        parts.push(`${f.months_reserves} mo reserves`);
      }
      if (o.program_expense_pct !== null && o.program_expense_pct !== undefined) {
        parts.push(`${o.program_expense_pct}% prog`);
      }
      line2.textContent = parts.join(" · ") || `Form ${f.form_type}`;
      td990.append(line1, line2);
      if (f.months_reserves !== null && Number(f.months_reserves) >= 36) {
        const flag = document.createElement("span");
        flag.className = "pill pill-warn";
        flag.style.marginTop = "0.2rem";
        flag.textContent = "High Reserves";
        td990.append(flag);
      }
    } else {
      const eBtn = document.createElement("button");
      eBtn.type = "button";
      eBtn.className = "btn btn-sm";
      eBtn.textContent = "Lookup 990";
      eBtn.addEventListener("click", () => enrichSingleOrg(o.id, eBtn));
      td990.append(eBtn);
    }

    // Verdict & Audit
    const tdAud = document.createElement("td");
    tdAud.dataset.label = "Verdict";
    const rowTop = document.createElement("div");
    rowTop.className = "row-inline";
    const vPill = document.createElement("span");
    vPill.className = `pill ${verdictPillClass(o.verdict)}`;
    vPill.textContent = verdictLabel(o.verdict);
    rowTop.append(vPill);
    if (o.avg_score !== null && o.avg_score !== undefined) {
      const sPill = document.createElement("span");
      sPill.className = "pill pill-muted num";
      sPill.textContent = `${o.avg_score.toFixed(1)}/5`;
      rowTop.append(sPill);
    }
    const fSub = document.createElement("div");
    fSub.className = "meta-inline";
    if (o.freshness === "overdue") {
      fSub.classList.add("text-warm");
      fSub.textContent = `Overdue · reviewed ${o.last_reviewed_at}`;
    } else if (o.last_reviewed_at) {
      fSub.textContent = `Reviewed ${o.last_reviewed_at}`;
    } else {
      fSub.textContent = o.status === "candidate" ? "Candidate org" : "Never audited";
    }
    tdAud.append(rowTop, fSub);

    // Actions
    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    tdAct.className = "num";
    const acts = document.createElement("div");
    acts.className = "row-actions";
    const reviewLink = createOrgLink(o.id, "Review", {
      className: "btn btn-sm",
      ariaLabel: `Review ${o.name}`,
    });
    const aiBtn = document.createElement("button");
    aiBtn.type = "button";
    aiBtn.className = "btn btn-ai btn-sm";
    const aiLbl = document.createElement("span");
    aiLbl.textContent = "AI Check";
    aiBtn.append(tbIcon("robot"), aiLbl);
    aiBtn.setAttribute("aria-label", `AI Check ${o.name}`);
    aiBtn.addEventListener("click", () => appHooks.promptOrgAiAudit(o));
    acts.append(reviewLink, aiBtn);
    tdAct.append(acts);

    tr.append(th, tdCause, tdAmt, tdCad, td990, tdAud, tdAct);
    tbody.append(tr);
  }
}

export function renderOrgsTable() {
  preserveViewportState(
    document.querySelector(".workspace-main, .main-pane"),
    _renderOrgsTableInner,
    { focusContainer: $("panel-orgs") },
  );
}

export function wireOrgsEvents() {
  $("org-search-input").addEventListener("input", (e) => {
    state.orgSearch = e.target.value;
    renderOrgsTable();
  });
  $("org-filter-select").addEventListener("change", (e) => {
    state.orgFilter = e.target.value;
    renderOrgsTable();
  });
  $("org-cause-filter").addEventListener("change", (e) => {
    state.orgCauseFilter = e.target.value;
    renderOrgsTable();
  });
  $("auto-assign-causes-btn").addEventListener("click", () =>
    appHooks.openAdvisorWithPrompt(
      "Review all of my organizations and actual giving history. Propose a clean set of cause buckets and target weights tailored to what I actually donate to (creating any needed buckets and pruning unused defaults via delete_slugs), and assign every unassigned organization to the right cause bucket in a single 1-click update_cause_targets proposal.",
    ),
  );
  $("add-org-btn").addEventListener("click", () => {
    appHooks.openAddOrgModal();
  });
  $("enrich-missing-btn").addEventListener("click", async () => {
    const btn = $("enrich-missing-btn");
    btn.disabled = true;
    btn.textContent = "Enriching 990s…";
    try {
      const res = await apiFetch("/api/orgs/enrich-missing", { method: "POST" });
      const banner = $("enrich-status-banner");
      banner.hidden = false;
      const parts = [];
      if (res.enriched?.length) {
        parts.push(`Synced Form 990s for ${res.enriched.length} org(s): ${res.enriched.join(", ")}.`);
      }
      if (res.needs_review?.length) {
        parts.push(`${res.needs_review.length} org(s) had multiple ProPublica matches — click Inspect to pick the exact EIN.`);
      }
      if (!parts.length) parts.push("All active organizations already have cached 990 filings.");
      banner.replaceChildren();
      const row = document.createElement("div");
      row.className = "row-inline";
      row.style.justifyContent = "space-between";
      const msgSpan = document.createElement("span");
      msgSpan.textContent = parts.join(" ");
      const disBtn = document.createElement("button");
      disBtn.type = "button";
      disBtn.className = "btn-icon btn-icon-ghost";
      disBtn.setAttribute("aria-label", "Dismiss");
      disBtn.append(tbIcon("close"));
      disBtn.addEventListener("click", () => {
        banner.hidden = true;
      });
      row.append(msgSpan, disBtn);
      banner.append(row);
      await appHooks.refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    } finally {
      btn.disabled = false;
      btn.textContent = "Enrich Missing 990s";
    }
  });
}
