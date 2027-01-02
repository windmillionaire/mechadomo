/* Giving Planner — Organizations Roster Table, Sortable Headers & Compare Selection Bar */

import { createCardActions, preserveViewportState, sortRows, tbIcon, wireSortableTable } from "toolbox-ui";
import { fmtCompactUsd, fmtUsd } from "../../charts.js";
import { apiFetch } from "../api.js";
import { $, applyNoAutofill, showToast, verdictLabel, verdictPillClass } from "../dom.js";
import { createOrgLink, getFilteredOrgs } from "../routing.js";
import { appHooks, state } from "../state.js";
import { enrichSingleOrg } from "./org_shared.js";

const MAX_COMPARE_SELECTION = 4;
let _orgsSortCtrl = null;

function _sortValueForOrg(org, key) {
  if (key === "name") return org.name || "";
  if (key === "cause") return org.cause_name || "";
  if (key === "trailing_12m") return Number(org.trailing_12m_usd || 0);
  if (key === "cadence") return org.cadence_label || "";
  if (key === "reserves") {
    const r = org.latest_990?.months_reserves;
    return r !== null && r !== undefined ? Number(r) : null;
  }
  if (key === "score") {
    return org.avg_score !== null && org.avg_score !== undefined ? Number(org.avg_score) : null;
  }
  return null;
}

export function renderOrgCompareBar() {
  const bar = $("org-compare-bar");
  if (!bar) return;
  const allOrgs = state.overview?.organizations || [];
  const orgMap = new Map(allOrgs.map((o) => [o.id, o]));
  state.compareOrgIds = state.compareOrgIds.filter((id) => orgMap.has(id)).slice(0, MAX_COMPARE_SELECTION);

  const count = state.compareOrgIds.length;
  bar.hidden = count === 0;
  if (count === 0) return;

  $("org-compare-count").textContent =
    count === 1 ? "1 selected · pick 1–3 more" : `${count} of ${MAX_COMPARE_SELECTION} selected`;

  const chipsHost = $("org-compare-chips");
  chipsHost.replaceChildren();
  for (const id of state.compareOrgIds) {
    const org = orgMap.get(id);
    if (!org) continue;
    const chip = document.createElement("span");
    chip.className = "compare-selected-chip";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = org.cause_color || "var(--accent)";
    sw.style.marginTop = "0";
    const lbl = document.createElement("span");
    lbl.textContent = org.name;
    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn-chip-close";
    rmBtn.setAttribute("aria-label", `Remove ${org.name} from comparison`);
    rmBtn.append(tbIcon("close", "sm"));
    rmBtn.addEventListener("click", () => {
      state.compareOrgIds = state.compareOrgIds.filter((x) => x !== id);
      renderOrgsTable();
    });
    chip.append(sw, lbl, rmBtn);
    chipsHost.append(chip);
  }

  const openBtn = $("org-compare-open-btn");
  openBtn.disabled = count < 2;
  const openLabel = count >= 2 ? `Compare (${count})` : "Compare";
  const openSpan = openBtn.querySelector("span");
  if (openSpan) openSpan.textContent = openLabel;
  else openBtn.textContent = openLabel;
}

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

  _syncOrgsFilterToggleLabel();
  renderOrgCompareBar();

  let filtered = getFilteredOrgs();
  if (state.orgSort?.key && (state.orgSort.direction === "ascending" || state.orgSort.direction === "descending")) {
    const sortType = ["trailing_12m", "reserves", "score"].includes(state.orgSort.key) ? "number" : "text";
    filtered = sortRows(filtered, {
      type: sortType,
      direction: state.orgSort.direction,
      getValue: (o) => _sortValueForOrg(o, state.orgSort.key),
    });
  }

  if (!filtered.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 8;
    td.className = "muted";
    td.textContent = orgs.length
      ? "No organizations match the current filter."
      : "No organizations yet. Import a Grant History CSV or add one above.";
    tr.append(td);
    tbody.append(tr);
    return;
  }

  for (const o of filtered) {
    const tr = document.createElement("tr");
    const isChecked = state.compareOrgIds.includes(o.id);
    if (isChecked) tr.classList.add("row-compare-selected");

    /** @type {HTMLButtonElement | null} */
    let mobileCompareBtn = null;

    // Compare checkbox cell (desktop table column; hidden on stacked mobile cards in favor of .tb-card-actions)
    const tdCmp = document.createElement("td");
    tdCmp.className = "compare-cell compare-col";
    tdCmp.dataset.label = "Compare";
    const cmpLbl = document.createElement("label");
    cmpLbl.className = "compare-check-lbl";
    const cmpIn = applyNoAutofill(document.createElement("input"));
    cmpIn.type = "checkbox";
    cmpIn.checked = isChecked;
    cmpIn.setAttribute("aria-label", `Select ${o.name} to compare`);

    const setCompareSelected = (nextSelected) => {
      if (nextSelected) {
        if (!state.compareOrgIds.includes(o.id)) {
          if (state.compareOrgIds.length >= MAX_COMPARE_SELECTION) {
            cmpIn.checked = false;
            showToast({ message: "Select up to 4 organizations to compare.", tone: "warm" });
            return;
          }
          state.compareOrgIds = [...state.compareOrgIds, o.id];
        }
      } else {
        state.compareOrgIds = state.compareOrgIds.filter((id) => id !== o.id);
      }
      const selected = state.compareOrgIds.includes(o.id);
      cmpIn.checked = selected;
      tr.classList.toggle("row-compare-selected", selected);
      if (mobileCompareBtn) {
        mobileCompareBtn.classList.toggle("is-active", selected);
        mobileCompareBtn.setAttribute("aria-pressed", String(selected));
        mobileCompareBtn.setAttribute(
          "aria-label",
          selected ? `Remove ${o.name} from comparison` : `Select ${o.name} to compare`,
        );
        const btnLbl = mobileCompareBtn.querySelector("span");
        if (btnLbl) btnLbl.textContent = selected ? "Selected" : "Compare";
      }
      _syncOrgsFilterToggleLabel();
      renderOrgCompareBar();
    };

    cmpIn.addEventListener("change", () => {
      setCompareSelected(cmpIn.checked);
    });
    cmpLbl.append(cmpIn);
    tdCmp.append(cmpLbl);

    // Th: Organization (real /orgs/<id> URL link — supports Cmd/middle-click in new tab)
    const th = document.createElement("th");
    th.scope = "row";
    th.dataset.sortValue = o.name || "";
    const nmLink = createOrgLink(o.id, o.name);
    const sub = document.createElement("div");
    sub.className = "meta-inline tnum";
    const loc = [o.city, o.state].filter(Boolean).join(", ");
    sub.textContent = [o.ein_formatted ? `EIN ${o.ein_formatted}` : "No EIN", loc].filter(Boolean).join(" · ");
    th.append(nmLink, sub);

    // Cause
    const tdCause = document.createElement("td");
    tdCause.dataset.label = "Cause";
    tdCause.dataset.sortValue = o.cause_name || "";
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
    tdAmt.dataset.sortValue = String(Number(o.trailing_12m_usd || 0));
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
    tdCad.dataset.sortValue = o.cadence_label || "";
    const cadMain = document.createElement("div");
    cadMain.textContent = o.cadence_label || "—";
    const cadSub = document.createElement("div");
    cadSub.className = "meta-inline tnum";
    cadSub.textContent = o.last_grant_date ? `Last ${o.last_grant_date}` : "No grants yet";
    tdCad.append(cadMain, cadSub);

    // 990 Snapshot
    const td990 = document.createElement("td");
    td990.dataset.label = "Form 990";
    td990.className = "num";
    const cell990 = document.createElement("div");
    cell990.className = "org-990-cell";
    if (o.latest_990) {
      const f = o.latest_990;
      if (f.months_reserves !== null && f.months_reserves !== undefined) {
        td990.dataset.sortValue = String(Number(f.months_reserves));
      }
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
      if (o.officer_comp_pct !== null && o.officer_comp_pct !== undefined) {
        parts.push(`${o.officer_comp_pct}% comp`);
      }
      line2.textContent = parts.join(" · ") || `Form ${f.form_type}`;
      cell990.append(line1, line2);
      if (f.months_reserves !== null && Number(f.months_reserves) >= 36) {
        const flag = document.createElement("span");
        flag.className = "pill pill-warn";
        flag.style.marginTop = "0.14rem";
        flag.textContent = "High Reserves";
        cell990.append(flag);
      }
    } else {
      const eBtn = document.createElement("button");
      eBtn.type = "button";
      eBtn.className = "btn btn-sm";
      eBtn.textContent = "Lookup 990";
      eBtn.addEventListener("click", () => enrichSingleOrg(o.id, eBtn));
      cell990.append(eBtn);
    }
    td990.append(cell990);

    // Verdict & Audit
    const tdAud = document.createElement("td");
    tdAud.dataset.label = "Verdict";
    if (o.avg_score !== null && o.avg_score !== undefined) {
      tdAud.dataset.sortValue = String(Number(o.avg_score));
    }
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

    // Actions (compact desktop Audit button; canonical flush .tb-card-actions footer on mobile cards)
    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    tdAct.className = "num actions-col table-actions-cell";
    const acts = document.createElement("div");
    acts.className = "row-actions table-row-actions-desktop";
    const aiBtn = document.createElement("button");
    aiBtn.type = "button";
    aiBtn.className = "btn btn-ai btn-sm";
    const aiLbl = document.createElement("span");
    aiLbl.textContent = "Audit";
    aiBtn.append(tbIcon("robot"), aiLbl);
    aiBtn.setAttribute("aria-label", `Audit ${o.name}`);
    aiBtn.addEventListener("click", () => appHooks.promptOrgAiAudit(o));
    acts.append(aiBtn);

    /** @type {import("toolbox-ui").CardPrimaryAction[]} */
    const orgCardPrimary = [
      {
        label: isChecked ? "Selected" : "Compare",
        icon: "check",
        active: isChecked,
        pressed: isChecked,
        ariaLabel: isChecked ? `Remove ${o.name} from comparison` : `Select ${o.name} to compare`,
        className: "org-card-compare-act",
        onClick: () => {
          setCompareSelected(!state.compareOrgIds.includes(o.id));
        },
      },
      {
        label: "Audit",
        icon: "robot",
        variant: "ai",
        ariaLabel: `Audit ${o.name}`,
        onClick: () => appHooks.promptOrgAiAudit(o),
      },
    ];
    const cardActions = createCardActions({
      primary: orgCardPrimary,
      ariaLabel: `Actions for ${o.name}`,
      className: "table-row-actions-mobile",
    });
    mobileCompareBtn = /** @type {HTMLButtonElement | null} */ (
      cardActions.querySelector(".org-card-compare-act")
    );

    tdAct.append(acts, cardActions);

    tr.append(tdCmp, th, tdCause, tdAmt, tdCad, td990, tdAud, tdAct);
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

function _syncOrgsFilterToggleLabel() {
  const btn = $("org-filters-toggle-btn");
  if (!btn) return;
  const activeCount = (state.orgFilter !== "all" ? 1 : 0) + (state.orgCauseFilter ? 1 : 0);
  const lbl = btn.querySelector("span");
  if (lbl) lbl.textContent = activeCount > 0 ? `Filters (${activeCount})` : "Filters";
  btn.classList.toggle("btn-ai", activeCount > 0);
}

export function wireOrgsEvents() {
  if (!_orgsSortCtrl) {
    _orgsSortCtrl = wireSortableTable($("orgs-table"), {
      domSort: true,
      onSort: ({ key, direction }) => {
        state.orgSort = { key, direction };
      },
    });
  }

  $("org-filters-toggle-btn")?.addEventListener("click", () => {
    const toolbar = $("orgs-toolbar");
    const btn = $("org-filters-toggle-btn");
    if (!toolbar || !btn) return;
    const isOpen = toolbar.classList.toggle("is-filters-open");
    btn.setAttribute("aria-expanded", String(isOpen));
  });

  $("org-compare-clear-btn").addEventListener("click", () => {
    state.compareOrgIds = [];
    renderOrgsTable();
  });
  $("org-compare-open-btn").addEventListener("click", () => {
    appHooks.openCompareView(state.compareOrgIds);
  });

  $("org-search-input").addEventListener("input", (e) => {
    state.orgSearch = e.target.value;
    renderOrgsTable();
  });
  $("org-filter-select").addEventListener("change", (e) => {
    state.orgFilter = e.target.value;
    _syncOrgsFilterToggleLabel();
    renderOrgsTable();
  });
  $("org-cause-filter").addEventListener("change", (e) => {
    state.orgCauseFilter = e.target.value;
    _syncOrgsFilterToggleLabel();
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
        const n = res.enriched.length;
        const names = res.enriched.join(", ");
        const tail = names.endsWith(".") ? "" : ".";
        parts.push(`Synced Form 990s for ${n} org${n === 1 ? "" : "s"}: ${names}${tail}`);
      }
      if (res.needs_review?.length) {
        const n = res.needs_review.length;
        parts.push(`${n} org${n === 1 ? "" : "s"} had multiple ProPublica matches — open the org to pick the exact EIN.`);
      }
      if (!parts.length) parts.push("All active organizations already have cached 990 filings.");
      banner.replaceChildren();
      const row = document.createElement("div");
      row.className = "enrich-banner-row";
      const msgSpan = document.createElement("span");
      msgSpan.className = "enrich-banner-msg";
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
