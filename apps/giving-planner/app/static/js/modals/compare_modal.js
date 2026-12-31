/* Giving Planner — Side-by-Side Charity Due-Diligence Matrix View (GIVING-2) */

import { tbIcon } from "toolbox-ui";
import { fmtCompactUsd, fmtUsd } from "../../charts.js";
import {
  $,
  computeAuditAverage,
  formatExternalRatingKey,
  scoreToneClass,
  showToast,
  verdictLabel,
  verdictPillClass,
} from "../dom.js";
import { switchTab } from "../routing.js";
import { appHooks, SCORE_AXES, state } from "../state.js";

const MAX_COMPARE_ORGS = 4;
const MIN_COMPARE_ORGS = 2;

let _mobilePair = ["", ""];

function _allOrgs() {
  return state.overview?.organizations || [];
}

function _getOrgById(id) {
  return _allOrgs().find((o) => o.id === id) || null;
}

function _ensureValidSelection(initialIds = null) {
  const all = _allOrgs();
  const validIds = new Set(all.map((o) => o.id));
  let chosen = Array.isArray(initialIds) ? initialIds : state.compareOrgIds;
  chosen = [...new Set(chosen.filter((id) => validIds.has(id)))].slice(0, MAX_COMPARE_ORGS);

  if (chosen.length < MIN_COMPARE_ORGS) {
    for (const o of all) {
      if (!chosen.includes(o.id)) chosen.push(o.id);
      if (chosen.length >= Math.min(3, all.length)) break;
    }
  }
  state.compareOrgIds = chosen;

  if (!_mobilePair[0] || !chosen.includes(_mobilePair[0])) {
    _mobilePair[0] = chosen[0] || "";
  }
  if (!_mobilePair[1] || !chosen.includes(_mobilePair[1]) || _mobilePair[1] === _mobilePair[0]) {
    _mobilePair[1] = chosen.find((id) => id !== _mobilePair[0]) || chosen[0] || "";
  }
}

function _formatReviewedFreshness(org) {
  if (org.freshness === "overdue") {
    const mo = org.days_since_review != null ? Math.max(1, Math.floor(Number(org.days_since_review) / 30)) : null;
    return {
      text: mo ? `Overdue · ${mo} mo ago` : `Overdue · ${org.last_reviewed_at || ""}`.trim(),
      tone: "text-warm",
    };
  }
  if (org.freshness === "due_soon") {
    return { text: `Due soon · ${org.last_reviewed_at || ""}`.trim(), tone: "text-warm" };
  }
  if (org.last_reviewed_at) {
    return { text: `Audited ${org.last_reviewed_at}`, tone: "muted" };
  }
  return {
    text: org.status === "candidate" ? "Candidate · Not audited" : "Never audited",
    tone: "text-warm",
  };
}

function _isMobileHidden(orgId) {
  if (!_mobilePair[0] && !_mobilePair[1]) return false;
  return orgId !== _mobilePair[0] && orgId !== _mobilePair[1];
}

function _renderComparePickers() {
  const all = _allOrgs();
  const causes = state.overview?.causes || [];

  const cf = $("compare-cause-filter");
  if (cf) {
    cf.replaceChildren(new Option("All Causes", ""), new Option("Unassigned", "unassigned"));
    for (const c of causes) cf.append(new Option(c.name, c.id));
    cf.value = state.compareCauseFilter || "";
  }

  const chipOrgs = all.filter((o) => {
    if (!state.compareCauseFilter) return true;
    if (state.compareCauseFilter === "unassigned") return !o.cause_bucket_id;
    return o.cause_bucket_id === state.compareCauseFilter;
  });

  const host = $("compare-chips-host");
  host.replaceChildren();
  for (const o of chipOrgs) {
    const active = state.compareOrgIds.includes(o.id);
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "tb-chip";
    chip.setAttribute("aria-pressed", String(active));
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = o.cause_color || "var(--accent)";
    sw.style.marginTop = "0";
    const lbl = document.createElement("span");
    lbl.textContent = o.name;
    chip.append(sw, lbl);
    chip.addEventListener("click", () => {
      if (active) {
        if (state.compareOrgIds.length <= MIN_COMPARE_ORGS) {
          showToast({ message: "Keep at least 2 organizations selected to compare.", tone: "warm" });
          return;
        }
        state.compareOrgIds = state.compareOrgIds.filter((id) => id !== o.id);
      } else {
        if (state.compareOrgIds.length >= MAX_COMPARE_ORGS) {
          showToast({ message: "Compare up to 4 organizations at once.", tone: "warm" });
          return;
        }
        state.compareOrgIds = [...state.compareOrgIds, o.id];
      }
      _ensureValidSelection(state.compareOrgIds);
      renderCompareView();
      appHooks.renderOrgsTable();
    });
    host.append(chip);
  }

  $("compare-count-lbl").textContent = `${state.compareOrgIds.length} of ${MAX_COMPARE_ORGS} selected`;
  const summaryNames = $("compare-picker-summary-names");
  if (summaryNames) {
    summaryNames.textContent = state.compareOrgIds
      .map((id) => _getOrgById(id)?.name)
      .filter(Boolean)
      .join(" · ");
  }

  // Mobile head-to-head pair pickers (all orgs selectable; choosing swaps into active selection)
  const selA = $("compare-mobile-a");
  const selB = $("compare-mobile-b");
  [selA, selB].forEach((sel, idx) => {
    sel.replaceChildren();
    for (const o of all) sel.append(new Option(o.name, o.id));
    sel.value = _mobilePair[idx] || "";
  });
}

function _renderCompareMatrix() {
  const cols = state.compareOrgIds.map(_getOrgById).filter(Boolean);
  const thead = $("compare-matrix-thead");
  const tbody = $("compare-matrix-tbody");
  thead.replaceChildren();
  tbody.replaceChildren();

  if (cols.length < 2) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.className = "muted";
    td.textContent = "Add at least 2 organizations to compare charities side-by-side.";
    tr.append(td);
    tbody.append(tr);
    return;
  }

  const setMobileColAttr = (el, orgId) => {
    if (_isMobileHidden(orgId)) {
      el.setAttribute("data-compare-col", "hidden");
    } else {
      el.setAttribute("data-compare-col", "visible");
    }
  };

  // Header row
  const htr = document.createElement("tr");
  const corner = document.createElement("th");
  corner.scope = "col";
  corner.textContent = "Criterion";
  htr.append(corner);

  for (const o of cols) {
    const th = document.createElement("th");
    th.scope = "col";
    setMobileColAttr(th, o.id);

    const nameBtn = document.createElement("button");
    nameBtn.type = "button";
    nameBtn.className = "compare-org-link";
    nameBtn.textContent = o.name;
    nameBtn.addEventListener("click", () => {
      state.compareViewOpen = false;
      appHooks.openOrgDossier(o.id, { pushHistory: true });
    });

    const badges = document.createElement("div");
    badges.className = "row-inline";
    badges.style.marginTop = "0.3rem";
    const vPill = document.createElement("span");
    vPill.className = `pill ${verdictPillClass(o.verdict)}`;
    vPill.textContent = verdictLabel(o.verdict);
    badges.append(vPill);

    const avg = o.avg_score ?? computeAuditAverage(o.latest_audit);
    if (avg !== null && avg !== undefined) {
      const sPill = document.createElement("span");
      sPill.className = "pill pill-muted num";
      sPill.textContent = `${Number(avg).toFixed(1)}/5`;
      badges.append(sPill);
    }

    const causeLine = document.createElement("div");
    causeLine.className = "meta-inline";
    if (o.cause_name) {
      const wrap = document.createElement("span");
      wrap.className = "swatch-label";
      const sw = document.createElement("span");
      sw.className = "swatch";
      sw.style.background = o.cause_color || "var(--accent)";
      const sp = document.createElement("span");
      sp.textContent = o.cause_name;
      wrap.append(sw, sp);
      causeLine.append(wrap);
    } else {
      causeLine.textContent = "Unassigned cause";
    }

    const sub = document.createElement("div");
    sub.className = "meta-inline num";
    sub.textContent = `${fmtUsd(o.trailing_12m_usd)} (12M) · ${o.cadence_label || "No grants"}`;

    th.append(nameBtn, badges, causeLine, sub);
    htr.append(th);
  }
  thead.append(htr);

  const addSection = (title) => {
    const tr = document.createElement("tr");
    tr.className = "tb-compare-section";
    const th = document.createElement("th");
    th.scope = "colgroup";
    th.colSpan = cols.length + 1;
    th.textContent = title;
    tr.append(th);
    tbody.append(tr);
  };

  // Section 1: 5-Axis Effectiveness Rubric
  addSection("5-Axis Effectiveness Rubric");
  for (const ax of SCORE_AXES) {
    const tr = document.createElement("tr");
    const rowTh = document.createElement("th");
    rowTh.scope = "row";
    rowTh.textContent = ax.label;
    tr.append(rowTh);

    const vals = cols.map((o) => {
      const v = o.latest_audit?.[ax.key];
      return v !== null && v !== undefined && !Number.isNaN(Number(v)) ? Number(v) : null;
    });
    const present = vals.filter((v) => v !== null);
    const best = present.length ? Math.max(...present) : null;
    const hasSpread = new Set(present).size > 1;

    cols.forEach((o, idx) => {
      const val = vals[idx];
      const td = document.createElement("td");
      setMobileColAttr(td, o.id);
      const isLeader = hasSpread && val !== null && val === best;
      if (isLeader) {
        td.setAttribute("data-leader", "true");
        td.classList.add("tb-compare-leader");
      }

      if (val === null) {
        const dash = document.createElement("span");
        dash.className = "muted";
        dash.textContent = "Not scored";
        td.append(dash);
      } else {
        const cell = document.createElement("div");
        cell.className = "compare-axis-cell";
        const topRow = document.createElement("div");
        topRow.className = "compare-axis-val num";
        const strong = document.createElement("strong");
        strong.textContent = `${val} / 5`;
        topRow.append(strong);
        if (isLeader) {
          const topBadge = document.createElement("span");
          topBadge.className = "tb-badge tb-badge-accent";
          topBadge.textContent = "Top";
          topRow.append(topBadge);
        }
        const track = document.createElement("div");
        track.className = "score-meter-track";
        const fill = document.createElement("div");
        fill.className = `score-meter-fill ${scoreToneClass(val)}`;
        fill.style.width = `${(val / 5) * 100}%`;
        track.append(fill);
        cell.append(topRow, track);
        td.append(cell);
      }
      tr.append(td);
    });
    tbody.append(tr);
  }

  // Section 2: IRS Form 990 Signals (ProPublica)
  addSection("IRS Form 990 Signals (ProPublica)");

  // Row: Latest Revenue & YoY
  {
    const tr = document.createElement("tr");
    const rowTh = document.createElement("th");
    rowTh.scope = "row";
    rowTh.textContent = "Latest Revenue & YoY";
    tr.append(rowTh);
    for (const o of cols) {
      const td = document.createElement("td");
      setMobileColAttr(td, o.id);
      const f = o.latest_990;
      if (f && f.total_revenue_usd != null) {
        const wrap = document.createElement("div");
        wrap.className = "row-inline num";
        const revEl = document.createElement("strong");
        revEl.textContent = fmtCompactUsd(f.total_revenue_usd);
        const fyEl = document.createElement("span");
        fyEl.className = "muted";
        fyEl.textContent = `FY${f.tax_year}`;
        wrap.append(revEl, fyEl);
        if (o.yoy_revenue_pct !== null && o.yoy_revenue_pct !== undefined) {
          const yoy = Number(o.yoy_revenue_pct);
          const dEl = document.createElement("span");
          dEl.className =
            yoy > 1 ? "tb-delta-pos" : yoy < -1 ? "tb-delta-neg" : "tb-delta-flat";
          dEl.textContent = `${yoy > 0 ? "+" : ""}${yoy.toFixed(1)}% YoY`;
          wrap.append(dEl);
        }
        td.append(wrap);
      } else {
        const m = document.createElement("span");
        m.className = "muted";
        m.textContent = "No 990 synced";
        td.append(m);
      }
      tr.append(td);
    }
    tbody.append(tr);
  }

  // Row: Reserve Runway
  {
    const tr = document.createElement("tr");
    const rowTh = document.createElement("th");
    rowTh.scope = "row";
    rowTh.textContent = "Reserve Runway";
    tr.append(rowTh);
    for (const o of cols) {
      const td = document.createElement("td");
      setMobileColAttr(td, o.id);
      const resMo = o.latest_990?.months_reserves;
      if (resMo !== null && resMo !== undefined) {
        const moNum = Number(resMo);
        const isHigh = moNum >= 36;
        const wrap = document.createElement("div");
        wrap.className = "row-inline num";
        const valSpan = document.createElement("span");
        valSpan.className = isHigh ? "text-warm strong" : "text-ok strong";
        valSpan.textContent = `${moNum.toFixed(1)} mo`;
        const flag = document.createElement("span");
        flag.className = isHigh ? "tb-badge tb-badge-warm" : "tb-badge tb-badge-ok";
        flag.textContent = isHigh ? "High" : "Room";
        wrap.append(valSpan, flag);
        td.append(wrap);
      } else {
        const m = document.createElement("span");
        m.className = "muted";
        m.textContent = "—";
        td.append(m);
      }
      tr.append(td);
    }
    tbody.append(tr);
  }

  // Row: Program Expense %
  {
    const tr = document.createElement("tr");
    const rowTh = document.createElement("th");
    rowTh.scope = "row";
    rowTh.textContent = "Program Expense %";
    tr.append(rowTh);
    const progVals = cols.map((o) => (o.program_expense_pct != null ? Number(o.program_expense_pct) : null));
    const presentProg = progVals.filter((v) => v !== null);
    const bestProg = presentProg.length ? Math.max(...presentProg) : null;
    const progSpread = new Set(presentProg).size > 1;
    cols.forEach((o, idx) => {
      const td = document.createElement("td");
      setMobileColAttr(td, o.id);
      const v = progVals[idx];
      if (v !== null) {
        if (progSpread && v === bestProg) {
          td.setAttribute("data-leader", "true");
          td.classList.add("tb-compare-leader");
        }
        const sp = document.createElement("span");
        sp.className = "num strong";
        sp.textContent = `${v.toFixed(1)}%`;
        td.append(sp);
      } else {
        const m = document.createElement("span");
        m.className = "muted";
        m.textContent = "—";
        td.append(m);
      }
      tr.append(td);
    });
    tbody.append(tr);
  }

  // Row: Officer Comp %
  {
    const tr = document.createElement("tr");
    const rowTh = document.createElement("th");
    rowTh.scope = "row";
    rowTh.textContent = "Officer Comp %";
    tr.append(rowTh);
    const offVals = cols.map((o) => (o.officer_comp_pct != null ? Number(o.officer_comp_pct) : null));
    const presentOff = offVals.filter((v) => v !== null);
    const lowestOff = presentOff.length ? Math.min(...presentOff) : null;
    const offSpread = new Set(presentOff).size > 1;
    cols.forEach((o, idx) => {
      const td = document.createElement("td");
      setMobileColAttr(td, o.id);
      const v = offVals[idx];
      if (v !== null) {
        if (offSpread && v === lowestOff) {
          td.setAttribute("data-leader", "true");
          td.classList.add("tb-compare-leader");
        }
        const sp = document.createElement("span");
        sp.className = v >= 3.5 ? "num text-warm strong" : "num";
        sp.textContent = `${v.toFixed(2)}%`;
        td.append(sp);
      } else {
        const m = document.createElement("span");
        m.className = "muted";
        m.textContent = "—";
        td.append(m);
      }
      tr.append(td);
    });
    tbody.append(tr);
  }

  // Section 3: External Evaluators & Review Status
  addSection("External Evaluators & Review Status");

  // External Ratings
  {
    const tr = document.createElement("tr");
    const rowTh = document.createElement("th");
    rowTh.scope = "row";
    rowTh.textContent = "External Ratings";
    tr.append(rowTh);
    for (const o of cols) {
      const td = document.createElement("td");
      setMobileColAttr(td, o.id);
      const entries = Object.entries(o.latest_audit?.external_ratings || {}).filter(
        ([, val]) => val !== null && val !== undefined && String(val).trim() !== "",
      );
      if (!entries.length) {
        const m = document.createElement("span");
        m.className = "muted";
        m.textContent = "None recorded";
        td.append(m);
      } else {
        const wrap = document.createElement("div");
        wrap.className = "compare-ratings-wrap";
        for (const [k, v] of entries) {
          const card = document.createElement("div");
          card.className = "compare-rating-card";
          const kEl = document.createElement("div");
          kEl.className = "compare-rating-source";
          kEl.textContent = formatExternalRatingKey(k);
          const vEl = document.createElement("div");
          vEl.className = "compare-rating-detail";
          vEl.textContent = String(v);
          card.append(kEl, vEl);
          wrap.append(card);
        }
        td.append(wrap);
      }
      tr.append(td);
    }
    tbody.append(tr);
  }

  // Audit Freshness
  {
    const tr = document.createElement("tr");
    const rowTh = document.createElement("th");
    rowTh.scope = "row";
    rowTh.textContent = "Audit Freshness";
    tr.append(rowTh);
    for (const o of cols) {
      const td = document.createElement("td");
      setMobileColAttr(td, o.id);
      const fr = _formatReviewedFreshness(o);
      const sp = document.createElement("span");
      sp.className = fr.tone;
      sp.textContent = fr.text;
      td.append(sp);
      tr.append(td);
    }
    tbody.append(tr);
  }

  // Next Step Actions
  {
    const tr = document.createElement("tr");
    const rowTh = document.createElement("th");
    rowTh.scope = "row";
    rowTh.textContent = "Next Step";
    tr.append(rowTh);
    for (const o of cols) {
      const td = document.createElement("td");
      setMobileColAttr(td, o.id);
      const stack = document.createElement("div");
      stack.className = "row-inline";

      const slateBtn = document.createElement("button");
      slateBtn.type = "button";
      slateBtn.className =
        o.verdict === "watch" || o.verdict === "trim" || o.verdict === "sunset"
          ? "btn btn-sm"
          : "btn btn-primary btn-sm";
      slateBtn.textContent = "+ Add to Slate";
      slateBtn.addEventListener("click", () => {
        appHooks.addOrgToDraftSlate(o);
      });

      const dossierBtn = document.createElement("button");
      dossierBtn.type = "button";
      dossierBtn.className = "btn btn-sm";
      dossierBtn.textContent = "Open Dossier";
      dossierBtn.addEventListener("click", () => {
        state.compareViewOpen = false;
        appHooks.openOrgDossier(o.id, { pushHistory: true });
      });

      stack.append(slateBtn, dossierBtn);
      td.append(stack);
      tr.append(td);
    }
    tbody.append(tr);
  }
}

export function renderCompareView() {
  if (!state.compareViewOpen) return;
  _ensureValidSelection(state.compareOrgIds);
  _renderComparePickers();
  _renderCompareMatrix();
}

export function openCompareView(initialIds = null) {
  const all = _allOrgs();
  if (all.length < MIN_COMPARE_ORGS) {
    showToast({ message: "Add at least 2 organizations before comparing.", tone: "warm" });
    return;
  }
  state.compareCauseFilter = "";
  state.selectedOrgId = "";
  state.selectedOrgDetail = null;
  state.compareViewOpen = true;
  _ensureValidSelection(initialIds);
  const picker = /** @type {HTMLDetailsElement | null} */ ($("compare-picker-disclosure"));
  if (picker) picker.open = false;
  switchTab("orgs", { updateHash: true, clearOrg: true, clearCompare: false });
  renderCompareView();
  const mainPane = $("workspace-main");
  if (mainPane) mainPane.scrollTop = 0;
}

export function wireCompareViewEvents() {
  $("compare-back-btn").addEventListener("click", () => {
    state.compareViewOpen = false;
    switchTab("orgs", { updateHash: false, clearCompare: true });
    appHooks.renderOrgsTable();
  });

  $("compare-cause-filter").addEventListener("change", (e) => {
    state.compareCauseFilter = e.target.value;
    _renderComparePickers();
  });

  const onMobilePairChange = (slotIdx, newId) => {
    if (!newId) return;
    const otherIdx = 1 - slotIdx;
    if (newId === _mobilePair[otherIdx]) {
      _mobilePair = [_mobilePair[1], _mobilePair[0]];
      renderCompareView();
      return;
    }
    _mobilePair[slotIdx] = newId;
    if (!state.compareOrgIds.includes(newId)) {
      if (state.compareOrgIds.length < MAX_COMPARE_ORGS) {
        state.compareOrgIds = [...state.compareOrgIds, newId];
      } else {
        const next = [...state.compareOrgIds];
        const replaceIdx = next.findIndex((id) => id !== _mobilePair[otherIdx]);
        if (replaceIdx >= 0) next[replaceIdx] = newId;
        state.compareOrgIds = next;
      }
    }
    renderCompareView();
    appHooks.renderOrgsTable();
  };

  $("compare-mobile-a").addEventListener("change", (e) => onMobilePairChange(0, e.target.value));
  $("compare-mobile-b").addEventListener("change", (e) => onMobilePairChange(1, e.target.value));

  $("compare-ai-btn").addEventListener("click", () => {
    const cols = state.compareOrgIds.map(_getOrgById).filter(Boolean);
    if (cols.length < 2) return;
    const summaryList = cols
      .map((o) => `**${o.name}** (org_id: \`${o.id}\`${o.ein_formatted ? `, EIN ${o.ein_formatted}` : ""})`)
      .join(" vs. ");
    appHooks.openAdvisorWithPrompt(
      `Compare these organizations side-by-side: ${summaryList}. Weigh their 5-axis effectiveness scores, Form 990 reserve runways, officer compensation %, external evaluations, and recommend how to allocate or rotate my recurring grants among them.`,
      { compare_org_ids: cols.map((o) => o.id) },
    );
  });

  const aiBtn = $("compare-ai-btn");
  if (aiBtn && !aiBtn.querySelector("tb-icon, svg")) {
    aiBtn.prepend(tbIcon("robot"));
  }
}
