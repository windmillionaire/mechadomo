/* Giving Planner — Shared Org Scorecard, Audit Card, Document Upload & 990 Enrichment Helpers */

import { renderMarkdown, tbIcon } from "toolbox-ui";
import { apiFetch } from "../api.js";
import {
  $,
  computeAuditAverage,
  formatAuditMarkdown,
  formatExternalRatingKey,
  scoreToneClass,
  showToast,
  verdictLabel,
  verdictPillClass,
} from "../dom.js";
import { appHooks, SCORE_AXES, state } from "../state.js";

export function renderScorecardBlock(container, audit) {
  container.replaceChildren();
  if (!audit) return;

  const hasScores = SCORE_AXES.some((a) => audit[a.key] !== null && audit[a.key] !== undefined);
  const extRatings = Object.entries(audit.external_ratings || {}).filter(
    ([, val]) => val !== null && val !== undefined && String(val).trim() !== "",
  );
  if (!hasScores && !extRatings.length) return;

  const wrap = document.createElement("div");
  wrap.className = "scorecard-wrap";

  if (hasScores) {
    const grid = document.createElement("div");
    grid.className = "scorecard-bars-grid";
    for (const axis of SCORE_AXES) {
      const raw = audit[axis.key];
      const hasVal = raw !== null && raw !== undefined && !Number.isNaN(Number(raw));
      const numVal = hasVal ? Math.max(0, Math.min(5, Number(raw))) : 0;

      const meter = document.createElement("div");
      meter.className = "score-meter";
      const head = document.createElement("div");
      head.className = "score-meter-head";
      const lbl = document.createElement("span");
      lbl.className = "score-meter-label";
      lbl.textContent = axis.label;
      const val = document.createElement("span");
      val.className = "score-meter-val num";
      val.textContent = hasVal ? `${numVal} / 5` : "—";
      head.append(lbl, val);

      const track = document.createElement("div");
      track.className = "score-meter-track";
      const fill = document.createElement("div");
      fill.className = `score-meter-fill${hasVal ? ` ${scoreToneClass(numVal)}` : ""}`;
      fill.style.width = hasVal ? `${(numVal / 5) * 100}%` : "0%";
      track.append(fill);

      meter.append(head, track);
      grid.append(meter);
    }
    wrap.append(grid);
  }

  if (extRatings.length) {
    const strip = document.createElement("div");
    strip.className = "external-ratings-strip";
    for (const [k, v] of extRatings) {
      const item = document.createElement("span");
      item.className = "external-rating-item";
      const kEl = document.createElement("span");
      kEl.className = "external-rating-key";
      kEl.textContent = `${formatExternalRatingKey(k)}:`;
      const vEl = document.createElement("span");
      vEl.textContent = String(v);
      item.append(kEl, vEl);
      strip.append(item);
    }
    wrap.append(strip);
  }

  container.append(wrap);
}

export function renderAuditEntryCard(audit, { showScores = true } = {}) {
  const card = document.createElement("div");
  card.className = "audit-entry-card";

  const head = document.createElement("div");
  head.className = "audit-entry-head";
  const left = document.createElement("div");
  left.className = "row-inline";
  const vPill = document.createElement("span");
  vPill.className = `pill ${verdictPillClass(audit.verdict)}`;
  vPill.textContent = verdictLabel(audit.verdict);
  left.append(vPill);

  const avg = computeAuditAverage(audit);
  if (avg !== null) {
    const sPill = document.createElement("span");
    sPill.className = "pill pill-muted num";
    sPill.textContent = `${avg.toFixed(1)}/5`;
    left.append(sPill);
  }

  const meta = document.createElement("span");
  meta.className = "meta-inline num";
  meta.style.marginTop = "0";
  meta.textContent = `${audit.reviewed_at || ""}${audit.created_by ? ` · by ${audit.created_by}` : ""}`;
  head.append(left, meta);
  card.append(head);

  if (showScores) {
    const parts = SCORE_AXES.filter((a) => audit[a.key] !== null && audit[a.key] !== undefined).map(
      (a) => `${a.label.split(" ")[0]} ${audit[a.key]}/5`,
    );
    if (parts.length) {
      const line = document.createElement("div");
      line.className = "audit-mini-scores num";
      line.textContent = parts.join(" · ");
      card.append(line);
    }
  }

  const extEntries = Object.entries(audit.external_ratings || {}).filter(
    ([, val]) => val !== null && val !== undefined && String(val).trim() !== "",
  );
  if (extEntries.length && showScores) {
    const strip = document.createElement("div");
    strip.className = "external-ratings-strip";
    strip.style.paddingTop = "0";
    strip.style.borderTop = "none";
    for (const [k, v] of extEntries) {
      const item = document.createElement("span");
      item.className = "external-rating-item";
      const kEl = document.createElement("span");
      kEl.className = "external-rating-key";
      kEl.textContent = `${formatExternalRatingKey(k)}:`;
      const vEl = document.createElement("span");
      vEl.textContent = String(v);
      item.append(kEl, vEl);
      strip.append(item);
    }
    card.append(strip);
  }

  const prose = document.createElement("div");
  prose.className = "audit-prose";
  const formatted = formatAuditMarkdown(audit.rationale_md || "");
  if (formatted) {
    renderMarkdown(prose, formatted);
  } else {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No written rationale recorded for this audit.";
    prose.append(p);
  }
  card.append(prose);
  return card;
}

export function renderOrgDocumentsList(container, org, { onAfterDelete }) {
  container.replaceChildren();
  const docs = org.documents || [];
  if (!docs.length) {
    container.textContent = "No annual reports or 990 PDFs uploaded yet.";
    return;
  }
  for (const d of docs) {
    const row = document.createElement("div");
    row.className = "holding-row";
    const left = document.createElement("span");
    left.textContent = `${d.filename} (${Math.round((d.text_length || 0) / 1000)}k chars extracted)`;
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
    delBtn.setAttribute("aria-label", `Delete document ${d.filename}`);
    delBtn.append(tbIcon("close"));
    delBtn.addEventListener("click", async () => {
      await apiFetch(`/api/orgs/${org.id}/documents/${d.id}`, { method: "DELETE" });
      await onAfterDelete();
    });
    row.append(left, delBtn);
    container.append(row);
  }
}

export async function enrichSingleOrg(orgId, btn = null, explicitEin = "", { forceRefresh = false } = {}) {
  const origLabel = btn?.textContent || "Fetch 990";
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Fetching…";
  }
  try {
    const res = await apiFetch(`/api/orgs/${orgId}/enrich-990`, {
      method: "POST",
      body: { ein: explicitEin, force_refresh: Boolean(explicitEin || forceRefresh) },
    });
    if (res.needs_selection && res.candidates?.length) {
      await appHooks.openOrgModal(orgId, { tab: "profile" });
      appHooks.renderProPublicaPicker(res.candidates, orgId);
      showToast({ message: "Multiple ProPublica matches found — pick the right entity in the dialog." });
    } else {
      showToast({
        message: res.cached ? "Form 990 data already up to date." : "Synced Form 990 financials from ProPublica.",
      });
      await appHooks.refreshAll();
      if ($("org-modal").open && state.activeOrgId === orgId) {
        const refreshed = await apiFetch(`/api/orgs/${orgId}`);
        appHooks.populateOrgModal(refreshed);
      }
    }
  } catch (err) {
    showToast({ message: err.message, tone: "danger" });
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = origLabel;
    }
  }
}

export async function uploadOrgDocument(orgId, file) {
  if (!file || !orgId) return;
  const fd = new FormData();
  fd.append("file", file);
  fd.append("doc_kind", "impact_report");
  try {
    await apiFetch(`/api/orgs/${orgId}/documents`, { method: "POST", body: fd });
    showToast({ message: `Uploaded & indexed ${file.name} for AI Advisor.` });
    if ($("org-modal").open && state.activeOrgId === orgId) {
      const refreshed = await apiFetch(`/api/orgs/${orgId}`);
      appHooks.populateOrgModal(refreshed);
    }
    if (state.selectedOrgId === orgId) {
      await appHooks.loadAndRenderOrgDossier(orgId);
    }
  } catch (err) {
    showToast({ message: err.message, tone: "danger" });
  }
}
