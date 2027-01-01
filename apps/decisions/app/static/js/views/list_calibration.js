/* Decisions — Decisions List, Calibration Journal & Confidence Ledger Views */

import { flushPendingUndoCommits, showToast, showUndoToast, tbIcon } from "toolbox-ui";
import { api, openDecision, refreshDecisions, setCurrentBundle } from "../api.js";
import { $, formatShortDate } from "../dom.js";
import { openNewDecisionDialog, openOutcomeDialog } from "../modals/dialogs.js";
import { appHooks, modeLabel, state, stepsForMode } from "../state.js";

const OUTCOME_BADGE_META = {
  glad: { label: "Outcome: Glad", cls: "badge-ok" },
  mixed: { label: "Outcome: Mixed", cls: "" },
  regret: { label: "Outcome: Regret", cls: "badge-danger" },
};

// ── Tab 2: Decisions List ────────────────────────────────────────────────────

export function renderDecisionsList() {
  const listEl = $("decisions-list");
  listEl.replaceChildren();
  const dueIds = new Set((state.calibration?.revisit_due || []).map((d) => d.id));
  const q = state.listSearch.trim().toLowerCase();

  const filtered = state.decisions.filter((d) => {
    if (state.pendingDelete?.decisionId === d.id || state.pendingDeletes.has(d.id)) return false;
    if (state.listFilter === "active" && d.status !== "active") return false;
    if (state.listFilter === "decided" && d.status !== "decided") return false;
    if (state.listFilter === "archived" && d.status !== "archived") return false;
    if (state.listFilter === "due" && !dueIds.has(d.id)) return false;
    if (q) {
      const hay = `${d.title} ${d.core_question || ""} ${d.chosen_option_title || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (filtered.length === 0) {
    const empty = document.createElement("div");
    empty.className = "card empty-decisions-card";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = q
      ? "No decisions match that search."
      : state.listFilter === "all"
        ? "No decisions yet. Start one to weigh options and trade-offs."
        : "No decisions in this view.";
    empty.append(p);
    if (!q && state.listFilter === "all") {
      const startBtn = document.createElement("button");
      startBtn.type = "button";
      startBtn.className = "btn btn-primary";
      const sp = document.createElement("span");
      sp.textContent = "New Decision";
      startBtn.append(tbIcon("plus", "sm"), sp);
      startBtn.addEventListener("click", () => openNewDecisionDialog());
      empty.append(startBtn);
    }
    listEl.append(empty);
    return;
  }

  for (const d of filtered) {
    const isDue = dueIds.has(d.id);
    const row = document.createElement("article");
    row.className = `decision-row-card${isDue ? " is-due" : ""}`;

    const main = document.createElement("div");
    main.className = "decision-row-main";
    const meta = document.createElement("div");
    meta.className = "decision-meta-row";
    const mBadge = document.createElement("span");
    mBadge.className = `badge ${d.mode === "guided" ? "badge-accent" : ""}`;
    mBadge.textContent = modeLabel(d.mode);
    const sBadge = document.createElement("span");
    sBadge.className = `badge ${d.status === "decided" ? "badge-ok" : ""}`;
    sBadge.textContent = d.status[0].toUpperCase() + d.status.slice(1);
    meta.append(mBadge, sBadge);

    if (isDue) {
      const dueB = document.createElement("span");
      dueB.className = "badge badge-warm";
      dueB.textContent = "Revisit Due";
      meta.append(dueB);
    }

    if (d.latest_outcome?.outcome_rating) {
      const oMeta = OUTCOME_BADGE_META[d.latest_outcome.outcome_rating];
      if (oMeta) {
        const outB = document.createElement("span");
        outB.className = `badge ${oMeta.cls}`;
        outB.textContent = oMeta.label;
        meta.append(outB);
      }
    }

    if ((d.status === "decided" || d.status === "archived") && d.confidence !== null && d.confidence !== undefined) {
      const confB = document.createElement("span");
      confB.className = "badge num";
      confB.textContent = `Conf ${d.confidence}/5`;
      meta.append(confB);
    }

    const title = document.createElement("h3");
    const titleBtn = document.createElement("button");
    titleBtn.type = "button";
    titleBtn.className = "card-link decision-title-btn";
    titleBtn.textContent = d.title;
    titleBtn.addEventListener("click", () => openDecision(d.id));
    title.append(titleBtn);

    const sub = document.createElement("p");
    sub.className = "muted tiny";
    const bits = [];
    if ((d.status === "decided" || d.status === "archived") && d.chosen_option_title) {
      bits.push(`Chose: ${d.chosen_option_title}`);
    } else {
      bits.push(`Step ${d.current_step}/${stepsForMode(d.mode).length}`);
    }
    if (d.option_count) bits.push(`${d.option_count} options`);
    if (d.status === "active" && d.open_worries_count > 0) {
      bits.push(`${d.open_worries_count} parked ${d.open_worries_count === 1 ? "thought" : "thoughts"}`);
    }
    if (d.revisit_date) bits.push(`Revisit ${d.revisit_date}`);
    bits.push(`Updated ${formatShortDate(d.updated_at)}`);
    sub.textContent = bits.join(" · ");

    main.append(meta, title, sub);

    const toggleArchive = async (triggerBtn) => {
      const isArch = d.status === "archived";
      if (triggerBtn) triggerBtn.disabled = true;
      const nextStatus = isArch ? "decided" : "archived";
      try {
        const data = await api(`/api/decisions/${encodeURIComponent(d.id)}`, {
          method: "PATCH",
          body: { status: nextStatus },
        });
        if (state.currentDecision?.id === d.id) {
          setCurrentBundle(data.decision, data.analysis);
          appHooks.renderWorkbench();
        }
        await refreshDecisions();
        renderDecisionsList();
        showToast(isArch ? "Decision restored to Decided." : "Decision archived.");
      } catch (err) {
        if (triggerBtn) triggerBtn.disabled = false;
        showToast(err.message || "Could not update decision.");
      }
    };

    const acts = document.createElement("div");
    acts.className = "decision-row-actions decision-row-actions-desktop";

    if (d.status === "decided") {
      const revBtn = document.createElement("button");
      revBtn.type = "button";
      revBtn.className = isDue ? "btn btn-primary btn-sm" : "btn btn-ghost btn-sm";
      const revSpan = document.createElement("span");
      revSpan.textContent = isDue ? "Log Check-In" : "Check In";
      revBtn.append(revSpan);
      revBtn.addEventListener("click", () => openOutcomeDialog(d));
      acts.append(revBtn);
    }

    if (d.status === "decided" || d.status === "archived") {
      const isArch = d.status === "archived";
      const archBtn = document.createElement("button");
      archBtn.type = "button";
      archBtn.className = isArch ? "btn btn-secondary btn-sm" : "btn btn-ghost btn-sm";
      const archSpan = document.createElement("span");
      archSpan.textContent = isArch ? "Unarchive" : "Archive";
      archBtn.append(archSpan);
      archBtn.addEventListener("click", () => toggleArchive(archBtn));
      acts.append(archBtn);
    }

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger-ghost btn-sm";
    const delSpan = document.createElement("span");
    delSpan.textContent = "Delete";
    delBtn.append(delSpan);
    delBtn.addEventListener("click", () => scheduleDeleteDecision(d));
    acts.append(delBtn);

    // Mobile calm overflow popover button (moves Delete/Archive out of card fold)
    const menuId = `dec-card-menu-${d.id}`;
    const moreBtn = document.createElement("button");
    moreBtn.type = "button";
    moreBtn.className = "btn-icon btn-icon-ghost decision-more-btn";
    moreBtn.setAttribute("popovertarget", menuId);
    moreBtn.setAttribute("aria-label", `More actions for ${d.title}`);
    moreBtn.append(tbIcon("more", "md"));

    const popover = document.createElement("div");
    popover.id = menuId;
    popover.setAttribute("popover", "auto");
    popover.className = "decision-card-popover";
    const hidePopover = () => {
      try {
        popover.hidePopover();
      } catch {
        // ignore if already closed
      }
    };

    if (d.status === "decided") {
      const popCheckBtn = document.createElement("button");
      popCheckBtn.type = "button";
      popCheckBtn.className = "decision-popover-item";
      const sp = document.createElement("span");
      sp.textContent = "Log Check-In";
      popCheckBtn.append(tbIcon("check", "sm"), sp);
      popCheckBtn.addEventListener("click", () => {
        hidePopover();
        openOutcomeDialog(d);
      });
      popover.append(popCheckBtn);
    }

    if (d.status === "decided" || d.status === "archived") {
      const isArch = d.status === "archived";
      const popArchBtn = document.createElement("button");
      popArchBtn.type = "button";
      popArchBtn.className = "decision-popover-item";
      const sp = document.createElement("span");
      sp.textContent = isArch ? "Unarchive" : "Archive";
      popArchBtn.append(tbIcon("bookmark", "sm"), sp);
      popArchBtn.addEventListener("click", () => {
        hidePopover();
        void toggleArchive(popArchBtn);
      });
      popover.append(popArchBtn);
    }

    const popDelBtn = document.createElement("button");
    popDelBtn.type = "button";
    popDelBtn.className = "decision-popover-item is-danger";
    const delPopSpan = document.createElement("span");
    delPopSpan.textContent = "Delete";
    popDelBtn.append(tbIcon("trash", "sm"), delPopSpan);
    popDelBtn.addEventListener("click", () => {
      hidePopover();
      scheduleDeleteDecision(d);
    });
    popover.append(popDelBtn);

    row.append(main, acts, moreBtn, popover);

    if (isDue) {
      const dueFoot = document.createElement("div");
      dueFoot.className = "decision-due-foot";
      const dueMeta = document.createElement("span");
      dueMeta.className = "tiny muted";
      dueMeta.textContent = d.revisit_date ? `Revisit due ${d.revisit_date}` : "Revisit due";
      const dueBtn = document.createElement("button");
      dueBtn.type = "button";
      dueBtn.className = "btn btn-primary btn-sm";
      const dueBtnSpan = document.createElement("span");
      dueBtnSpan.textContent = "Log Check-In";
      dueBtn.append(dueBtnSpan);
      dueBtn.addEventListener("click", () => openOutcomeDialog(d));
      dueFoot.append(dueMeta, dueBtn);
      row.append(dueFoot);
    }

    listEl.append(row);
  }
}

export function scheduleDeleteDecision(dec) {
  flushPendingUndoCommits({ keepalive: false });
  const wasCurrent = state.currentDecision?.id === dec.id;
  if (wasCurrent) {
    state.currentDecision = null;
    state.currentAnalysis = null;
  }
  state.pendingDelete = { decisionId: dec.id };
  state.pendingDeletes.add(dec.id);
  renderDecisionsList();
  appHooks.updateTabBadges();
  appHooks.renderWorkbench();
  showUndoToast(`Deleted "${dec.title}"`, {
    durationMs: 5000,
    tone: "danger",
    keepaliveUrl: `/api/decisions/${encodeURIComponent(dec.id)}`,
    keepaliveMethod: "DELETE",
    onUndo: () => {
      state.pendingDeletes.delete(dec.id);
      if (state.pendingDelete?.decisionId === dec.id) state.pendingDelete = null;
      renderDecisionsList();
      appHooks.updateTabBadges();
      if (wasCurrent) openDecision(dec.id);
    },
    onCommit: ({ keepalive } = {}) => {
      if (state.pendingDelete?.decisionId === dec.id) state.pendingDelete = null;
      if (keepalive) {
        state.pendingDeletes.delete(dec.id);
        return;
      }
      refreshDecisions()
        .catch(() => undefined)
        .finally(() => {
          state.pendingDeletes.delete(dec.id);
          renderDecisionsList();
          appHooks.updateTabBadges();
        });
    },
  });
}

// ── Tab 3: Calibration Journal ───────────────────────────────────────────────

export function renderCalibrationTab() {
  const cal = state.calibration;
  if (!cal) return;
  $("calibration-insight").textContent = cal.insight_line || "";

  const countsEl = $("calibration-counts");
  if (countsEl) {
    countsEl.replaceChildren();
    const activeB = document.createElement("span");
    activeB.className = "badge num";
    activeB.textContent = `${cal.counts.active} Active`;
    const decidedB = document.createElement("span");
    decidedB.className = "badge badge-ok num";
    decidedB.textContent = `${cal.counts.decided} Decided`;
    countsEl.append(activeB, decidedB);
  }

  const statsEl = $("calibration-stats");
  statsEl.replaceChildren();
  const cards = [
    [
      "Avg Confidence",
      cal.metrics.avg_confidence !== null && cal.metrics.avg_confidence !== undefined
        ? `${cal.metrics.avg_confidence} / 5`
        : "—",
    ],
    [
      "Glad I Chose It",
      cal.metrics.glad_rate_pct !== null ? `${cal.metrics.glad_rate_pct}%` : "—",
    ],
  ];
  for (const [label, value] of cards) {
    const c = document.createElement("div");
    c.className = "stat-card";
    const l = document.createElement("span");
    l.className = "muted tiny";
    l.textContent = label;
    const v = document.createElement("span");
    v.className = "stat-value";
    v.textContent = value;
    c.append(l, v);
    statsEl.append(c);
  }

  // Confidence-vs-Outcome Calibration Ledger
  const confCard = $("calibration-confidence-card");
  const bucketsEl = $("calibration-buckets");
  if (confCard && bucketsEl) {
    bucketsEl.replaceChildren();
    const buckets = Array.isArray(cal.confidence_buckets) ? cal.confidence_buckets : [];
    const hasBucketData = buckets.some((b) => Number(b.reviewed || 0) > 0);
    confCard.hidden = !hasBucketData;
    if (hasBucketData) {
      for (const b of buckets) {
        const reviewed = Number(b.reviewed || 0);
        const glad = Number(b.glad || 0);
        const pct = b.glad_rate_pct !== null && b.glad_rate_pct !== undefined ? Number(b.glad_rate_pct) : 0;

        const row = document.createElement("div");
        row.className = "cal-bucket-row";

        const labelEl = document.createElement("span");
        labelEl.className = "cal-bucket-label tiny";
        labelEl.textContent = b.label;

        const barTrack = document.createElement("div");
        barTrack.className = "tb-progress cal-bucket-track";
        barTrack.setAttribute("role", "img");
        barTrack.setAttribute(
          "aria-label",
          reviewed > 0 ? `${b.label}: ${glad} of ${reviewed} glad (${pct}%)` : `${b.label}: no check-ins`,
        );
        const fill = document.createElement("span");
        fill.className = "tb-progress-fill";
        fill.style.setProperty("--progress", String(reviewed > 0 ? Math.max(0, Math.min(1, pct / 100)) : 0));
        barTrack.append(fill);

        const countEl = document.createElement("span");
        countEl.className = "cal-bucket-count num tiny muted";
        countEl.textContent = reviewed > 0 ? `${glad}/${reviewed} glad (${pct}%)` : "No check-ins";

        row.append(labelEl, barTrack, countEl);
        bucketsEl.append(row);
      }
    }
  }

  const dueEl = $("revisit-due-list");
  dueEl.replaceChildren();
  if (!cal.revisit_due?.length) {
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "Nothing due for review right now.";
    dueEl.append(p);
  } else {
    for (const d of cal.revisit_due) {
      const row = document.createElement("div");
      row.className = "score-row";
      const info = document.createElement("div");
      info.className = "score-row-label";
      const t = document.createElement("strong");
      t.textContent = d.title;
      const m = document.createElement("span");
      m.className = "muted tiny";
      m.textContent = `Revisit date: ${d.revisit_date}${d.chosen_option_title ? ` · Chose: ${d.chosen_option_title}` : ""}`;
      info.append(t, m);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-primary btn-sm";
      const sp = document.createElement("span");
      sp.textContent = "Log Check-In";
      btn.append(sp);
      btn.addEventListener("click", () => openOutcomeDialog(d));
      row.append(info, btn);
      dueEl.append(row);
    }
  }

  const upEl = $("revisit-upcoming-list");
  upEl.replaceChildren();
  if (!cal.revisit_upcoming?.length) {
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "No upcoming revisit dates scheduled.";
    upEl.append(p);
  } else {
    for (const d of cal.revisit_upcoming) {
      const row = document.createElement("div");
      row.className = "score-row score-row-clickable";
      const info = document.createElement("div");
      info.className = "score-row-label";
      const titleBtn = document.createElement("button");
      titleBtn.type = "button";
      titleBtn.className = "card-link decision-title-btn";
      titleBtn.textContent = d.title;
      titleBtn.addEventListener("click", () => openDecision(d.id));
      const m = document.createElement("span");
      m.className = "muted tiny";
      m.textContent = `Scheduled for ${d.revisit_date}`;
      info.append(titleBtn, m);
      row.append(info);
      upEl.append(row);
    }
  }

  const outEl = $("recent-outcomes-list");
  outEl.replaceChildren();
  if (!cal.recent_outcomes?.length) {
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "No check-ins logged yet.";
    outEl.append(p);
  } else {
    const ratingLbl = { glad: "Glad I chose it", mixed: "Mixed", regret: "Would pick differently" };
    const worryLbl = { no: "Worry didn't happen", partly: "Worry partly happened", yes: "Worry happened" };
    for (const o of cal.recent_outcomes) {
      const item = document.createElement("div");
      item.className = "option-item";
      const h = document.createElement("div");
      h.className = "item-head";
      const t = document.createElement("strong");
      t.textContent = o.decision_title || "Decision";
      const badges = document.createElement("div");
      badges.className = "inline-row";
      const rb = document.createElement("span");
      rb.className = `badge ${o.outcome_rating === "glad" ? "badge-ok" : o.outcome_rating === "regret" ? "badge-danger" : ""}`;
      rb.textContent = ratingLbl[o.outcome_rating] || o.outcome_rating;
      const wb = document.createElement("span");
      wb.className = `badge ${o.worry_happened === "no" ? "badge-ok" : o.worry_happened === "yes" ? "badge-warm" : ""}`;
      wb.textContent = worryLbl[o.worry_happened] || o.worry_happened;
      badges.append(rb, wb);
      h.append(t, badges);
      item.append(h);
      if (o.takeaway) {
        const p = document.createElement("p");
        p.className = "muted tiny";
        p.textContent = o.takeaway;
        item.append(p);
      }
      outEl.append(item);
    }
  }
}
