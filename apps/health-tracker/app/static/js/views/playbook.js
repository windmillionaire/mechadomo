/* Health Tracker — Playbook Tab (Proven Habits, Experiments, Ideas & Protocols) */

import { renderMarkdown, showToast, tbIcon } from "toolbox-ui";
import { apiJson, loadAllData, scheduleUndoableDelete } from "../api.js";
import { $, addIsoDays, localIsoDate } from "../dom.js";
import { formatHabitTimingLine, formatStatusLabel } from "../format.js";
import { openEditInterventionDialog, openEditProtocolDialog } from "../modals/editors.js";
import { METRIC_LABELS, pendingDeletes, state } from "../state.js";
import { buildDots7d, buildTodayStatusBadge, renderDailyPlaybook, toggleInterventionToday } from "./today.js";

export function renderPlaybookTab(interventions, protocols = state.protocols || []) {
  const activeEl = $("playbook-active-list");
  const testEl = $("playbook-testing-list");
  const ideasEl = $("playbook-ideas-list");
  const archEl = $("playbook-archived-list");
  activeEl.replaceChildren();
  testEl.replaceChildren();
  if (ideasEl) ideasEl.replaceChildren();
  archEl.replaceChildren();

  const playbook = interventions.filter((i) => i.status === "playbook");
  const testing = interventions.filter((i) => i.status === "testing");
  const ideas = interventions.filter((i) => i.status === "idea");
  const archived = interventions.filter((i) => i.status === "archived" || i.status === "paused");

  if (!playbook.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No proven habits yet. Graduate an experiment to track it here.";
    activeEl.append(p);
  }
  for (const iv of playbook) {
    const card = document.createElement("div");
    card.className = `exp-card${iv.regression_alert ? " has-regression" : ""}`;

    const top = document.createElement("div");
    top.className = "row-between";
    const left = document.createElement("div");
    const titleRow = document.createElement("div");
    titleRow.className = "row-inline";
    const h = document.createElement("strong");
    h.textContent = iv.title;
    titleRow.append(h);
    const stBadge = buildTodayStatusBadge(iv);
    if (stBadge) titleRow.append(stBadge);
    const rule = document.createElement("div");
    rule.className = "muted";
    rule.style.fontSize = "0.84rem";
    rule.textContent = iv.rule_text;
    const timing = document.createElement("div");
    timing.className = "habit-timing-line";
    timing.textContent = formatHabitTimingLine(iv);
    left.append(titleRow, rule, timing);

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const isManualDone = iv.today_status === "done" && iv.today_source === "manual";
    const doneBtn = document.createElement("button");
    doneBtn.type = "button";
    doneBtn.className = iv.today_status === "done" ? "btn btn-ok btn-sm" : "btn btn-sm";
    const doneLbl = document.createElement("span");
    doneLbl.textContent = iv.today_status === "done" ? "Done Today" : "Mark Done";
    if (iv.today_status === "done") {
      doneBtn.append(tbIcon("check", "sm"), doneLbl);
    } else {
      doneBtn.append(doneLbl);
    }
    doneBtn.addEventListener("click", () =>
      toggleInterventionToday(iv.id, isManualDone ? "clear" : "done", doneBtn),
    );

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditInterventionDialog(iv));

    const pauseBtn = document.createElement("button");
    pauseBtn.type = "button";
    pauseBtn.className = "btn btn-ghost btn-sm";
    pauseBtn.textContent = "Pause";
    pauseBtn.addEventListener("click", async () => {
      try {
        await apiJson(`/api/interventions/${iv.id}`, { method: "PATCH", body: JSON.stringify({ status: "paused" }) });
        showToast(`Paused "${iv.title}"`, { tone: "info" });
        await loadAllData();
      } catch (err) {
        showToast(`Could not pause habit: ${err.message}`, { tone: "danger" });
      }
    });
    actions.append(doneBtn, editBtn, pauseBtn);
    top.append(left, actions);

    const stats = document.createElement("div");
    stats.className = "habit-meta-row";
    const pills = document.createElement("div");
    pills.className = "row-inline";
    if (iv.proven_effect_summary) {
      const p1 = document.createElement("span");
      p1.className = "pill pill-ok pill-wrap";
      p1.textContent = iv.proven_effect_summary;
      pills.append(p1);
    }
    const p2 = document.createElement("span");
    p2.className = "muted num";
    p2.style.fontSize = "0.78rem";
    p2.textContent = `7d: ${iv.adherence_7d_done}/${iv.adherence_7d_total} · 30d: ${iv.adherence_30d_done}/${iv.adherence_30d_total} · Streak: ${iv.streak_days}d`;
    pills.append(p2);
    stats.append(pills, buildDots7d(iv.recent_dots, iv.id));

    card.append(top, stats);
    if (iv.regression_alert) {
      const warn = document.createElement("div");
      warn.className = "text-warm strong regression-alert-line";
      warn.style.fontSize = "0.84rem";
      const warnText = document.createElement("span");
      warnText.textContent = `Regression Watch: ${iv.regression_alert.message}`;
      warn.append(tbIcon("alert", "sm"), warnText);
      card.append(warn);
    }
    activeEl.append(card);
  }

  if (!testing.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No active experiments.";
    testEl.append(p);
  }
  for (const iv of testing) {
    const card = document.createElement("div");
    card.className = "exp-card";

    const top = document.createElement("div");
    top.className = "row-between";
    const left = document.createElement("div");
    const titleRow = document.createElement("div");
    titleRow.className = "row-inline";
    const h = document.createElement("strong");
    h.textContent = iv.title;
    titleRow.append(h);
    const stBadge = buildTodayStatusBadge(iv);
    if (stBadge) titleRow.append(stBadge);
    const sub = document.createElement("div");
    sub.className = "muted";
    sub.style.fontSize = "0.84rem";
    sub.textContent = `${iv.rule_text} · Day ${iv.days_active}/${iv.planned_days} (started ${iv.start_date})`;
    const timing = document.createElement("div");
    timing.className = "habit-timing-line";
    timing.textContent = formatHabitTimingLine(iv);
    left.append(titleRow, sub, timing);

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const gradBtn = document.createElement("button");
    gradBtn.type = "button";
    gradBtn.className = "btn btn-ok btn-sm";
    gradBtn.textContent = "Keep as Habit";
    gradBtn.addEventListener("click", async () => {
      try {
        const deltaStr =
          iv.delta !== null && iv.delta !== undefined
            ? `${iv.delta > 0 ? "+" : ""}${iv.delta} ${iv.metric_unit} ${iv.metric_label} vs. baseline`
            : "Graduated from trial";
        await apiJson(`/api/interventions/${iv.id}/graduate`, {
          method: "POST",
          body: JSON.stringify({ proven_effect_summary: deltaStr }),
        });
        showToast(`Graduated "${iv.title}" to Proven Habits`, { tone: "ok" });
        await loadAllData();
      } catch (err) {
        showToast(`Could not graduate experiment: ${err.message}`, { tone: "danger" });
      }
    });

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditInterventionDialog(iv));

    const archBtn = document.createElement("button");
    archBtn.type = "button";
    archBtn.className = "btn btn-ghost btn-sm text-danger";
    archBtn.textContent = "Archive (Didn't Help)";
    archBtn.addEventListener("click", async () => {
      try {
        await apiJson(`/api/interventions/${iv.id}`, {
          method: "PATCH",
          body: JSON.stringify({ status: "archived", outcome_notes: "Archived after trial — did not show enough benefit." }),
        });
        showToast(`Archived "${iv.title}"`, { tone: "info" });
        await loadAllData();
      } catch (err) {
        showToast(`Could not archive experiment: ${err.message}`, { tone: "danger" });
      }
    });
    actions.append(gradBtn, editBtn, archBtn);
    top.append(left, actions);

    const deltaLine = document.createElement("div");
    deltaLine.className = "habit-meta-row";
    const deltaLeft = document.createElement("div");
    deltaLeft.className = "row-inline";
    const deltaPill = document.createElement("span");
    deltaPill.className = `pill pill-wrap num ${iv.improving === true ? "pill-ok" : iv.improving === false ? "pill-warn" : ""}`;
    const lagNote = Number(iv.outcome_lag_days || 0) >= 1 ? ` · +${iv.outcome_lag_days}d lag` : "";
    if (iv.baseline_avg !== null && iv.during_avg !== null) {
      const sign = iv.delta > 0 ? "+" : "";
      deltaPill.textContent = `${iv.metric_label}: Baseline ${iv.baseline_avg} → During ${iv.during_avg} ${iv.metric_unit} (${sign}${iv.delta}${lagNote})`;
    } else {
      deltaPill.textContent = `${iv.metric_label}: Gathering baseline & trial data${lagNote}`;
    }
    const adhTxt = document.createElement("span");
    adhTxt.className = "muted num";
    adhTxt.style.fontSize = "0.78rem";
    adhTxt.textContent = `7d: ${iv.adherence_7d_done}/${iv.adherence_7d_total}`;
    deltaLeft.append(deltaPill, adhTxt);
    deltaLine.append(deltaLeft, buildDots7d(iv.recent_dots, iv.id));
    card.append(top, deltaLine);
    testEl.append(card);
  }

  // Ideas / Up Next Backlog Lane
  if (ideasEl) {
    if (!ideas.length) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "No saved ideas yet.";
      ideasEl.append(p);
    }
    for (const iv of ideas) {
      const card = document.createElement("div");
      card.className = "idea-card";

      const head = document.createElement("div");
      head.className = "idea-head";

      const titleWrap = document.createElement("div");
      titleWrap.className = "idea-title-wrap";
      const h = document.createElement("strong");
      h.textContent = iv.title;
      const metricPill = document.createElement("span");
      metricPill.className = "pill";
      metricPill.textContent = iv.metric_label || METRIC_LABELS[iv.target_metric] || iv.target_metric || "Sleep";
      titleWrap.append(h, metricPill);

      const trialDays = Math.max(3, Number(iv.planned_days || 14));
      const actions = document.createElement("div");
      actions.className = "row-inline";
      const startBtn = document.createElement("button");
      startBtn.type = "button";
      startBtn.className = "btn btn-primary btn-sm";
      startBtn.textContent = `Start ${trialDays}-Day Trial`;
      startBtn.addEventListener("click", async () => {
        startBtn.disabled = true;
        try {
          const today = localIsoDate();
          await apiJson(`/api/interventions/${iv.id}`, {
            method: "PATCH",
            body: JSON.stringify({
              status: "testing",
              start_date: today,
              planned_end_date: addIsoDays(today, trialDays),
            }),
          });
          showToast(`Started ${trialDays}-day trial: "${iv.title}"`, { tone: "ok" });
          await loadAllData();
        } catch (err) {
          startBtn.disabled = false;
          showToast(`Could not start trial: ${err.message}`, { tone: "danger" });
        }
      });

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => openEditInterventionDialog(iv));

      const remBtn = document.createElement("button");
      remBtn.type = "button";
      remBtn.className = "btn btn-ghost btn-sm text-danger";
      remBtn.textContent = "Remove";
      remBtn.addEventListener("click", () => {
        const snapshot = iv;
        scheduleUndoableDelete({
          key: `intervention:${iv.id}`,
          label: `idea "${iv.title}"`,
          deleteUrl: `/api/interventions/${iv.id}`,
          removeLocal: () => {
            if (state.dashboard?.interventions) {
              state.dashboard.interventions = state.dashboard.interventions.filter((x) => x.id !== iv.id);
            }
            renderPlaybookTab(state.dashboard?.interventions || [], state.protocols || []);
          },
          restoreLocal: () => {
            if (state.dashboard?.interventions && !state.dashboard.interventions.some((x) => x.id === snapshot.id)) {
              state.dashboard.interventions = [...state.dashboard.interventions, snapshot];
            }
            renderPlaybookTab(state.dashboard?.interventions || [], state.protocols || []);
          },
          onCommitted: () => loadAllData(),
        });
      });

      actions.append(startBtn, editBtn, remBtn);
      head.append(titleWrap, actions);
      card.append(head);

      if ((iv.rule_text || "").trim() && iv.rule_text.trim() !== iv.title.trim()) {
        const ruleEl = document.createElement("div");
        ruleEl.className = "idea-rule";
        ruleEl.textContent = iv.rule_text.trim();
        card.append(ruleEl);
      }
      if ((iv.hypothesis || "").trim()) {
        const hypEl = document.createElement("div");
        hypEl.className = "idea-hyp";
        hypEl.textContent = iv.hypothesis.trim();
        card.append(hypEl);
      }
      if (iv.auto_detect_rule || Number(iv.outcome_lag_days || 0) >= 1) {
        const timingEl = document.createElement("div");
        timingEl.className = "habit-timing-line";
        timingEl.textContent = formatHabitTimingLine(iv);
        card.append(timingEl);
      }
      ideasEl.append(card);
    }
  }

  // Protocols & Guides Reference Section
  renderProtocolsSection(protocols);

  if (!archived.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No paused or archived interventions yet.";
    archEl.append(p);
  }
  for (const iv of archived) {
    const row = document.createElement("div");
    row.className = "playbook-item";
    const top = document.createElement("div");
    top.className = "row-between";
    const left = document.createElement("div");
    const h = document.createElement("strong");
    h.textContent = iv.title;
    const tag = document.createElement("span");
    tag.className = "pill";
    tag.style.marginInlineStart = "0.4rem";
    tag.textContent = formatStatusLabel(iv.status);
    const notes = document.createElement("div");
    notes.className = "muted";
    notes.style.fontSize = "0.82rem";
    notes.textContent = iv.outcome_notes || iv.proven_effect_summary || iv.rule_text;
    left.append(h, tag, notes);

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const retest = document.createElement("button");
    retest.type = "button";
    retest.className = "btn btn-sm";
    retest.textContent = iv.status === "paused" ? "Resume Habit" : "Re-test";
    retest.addEventListener("click", async () => {
      try {
        await apiJson(`/api/interventions/${iv.id}`, {
          method: "PATCH",
          body: JSON.stringify({
            status: iv.status === "paused" ? "playbook" : "testing",
            start_date: localIsoDate(),
          }),
        });
        showToast(iv.status === "paused" ? `Resumed "${iv.title}"` : `Re-started "${iv.title}"`, { tone: "ok" });
        await loadAllData();
      } catch (err) {
        showToast(`Could not update habit: ${err.message}`, { tone: "danger" });
      }
    });
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditInterventionDialog(iv));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-ghost btn-sm text-danger";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", () => {
      const snapshot = iv;
      scheduleUndoableDelete({
        key: `intervention:${iv.id}`,
        label: `"${iv.title}"`,
        deleteUrl: `/api/interventions/${iv.id}`,
        removeLocal: () => {
          if (state.dashboard?.interventions) {
            state.dashboard.interventions = state.dashboard.interventions.filter((x) => x.id !== iv.id);
          }
          renderPlaybookTab(state.dashboard?.interventions || [], state.protocols || []);
          renderDailyPlaybook(state.dashboard?.interventions || []);
        },
        restoreLocal: () => {
          if (state.dashboard?.interventions && !state.dashboard.interventions.some((x) => x.id === snapshot.id)) {
            state.dashboard.interventions = [...state.dashboard.interventions, snapshot];
          }
          renderPlaybookTab(state.dashboard?.interventions || [], state.protocols || []);
          renderDailyPlaybook(state.dashboard?.interventions || []);
        },
        onCommitted: () => loadAllData(),
      });
    });
    actions.append(retest, editBtn, delBtn);
    top.append(left, actions);
    row.append(top);
    archEl.append(row);
  }
}

export function renderProtocolsSection(protocols = []) {
  const listEl = $("protocols-list");
  if (!listEl) return;
  listEl.replaceChildren();
  const visible = (protocols || []).filter((p) => !pendingDeletes.has(`protocol:${p.id}`));
  if (!visible.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No protocols saved yet.";
    listEl.append(p);
    return;
  }

  for (const proto of visible) {
    const card = document.createElement("article");
    card.className = "protocol-card";

    const head = document.createElement("div");
    head.className = "protocol-head";

    const copy = document.createElement("div");
    copy.className = "protocol-head-copy";
    const title = document.createElement("strong");
    title.className = "protocol-title";
    title.textContent = proto.title;
    copy.append(title);

    if ((proto.when_to_use || "").trim()) {
      const when = document.createElement("div");
      when.className = "protocol-when";
      const lbl = document.createElement("span");
      lbl.className = "protocol-when-label";
      lbl.textContent = "When to use: ";
      when.append(lbl, document.createTextNode(proto.when_to_use.trim()));
      copy.append(when);
    }

    const tags = Array.isArray(proto.tags) ? proto.tags.filter(Boolean) : [];
    if (tags.length) {
      const tagWrap = document.createElement("div");
      tagWrap.className = "tag-list";
      const ACRONYMS = { cbti: "CBT-I", bp: "BP", hrv: "HRV", rem: "REM", rhr: "RHR", na: "Na" };
      for (const t of tags) {
        const chip = document.createElement("span");
        chip.className = "tag-chip";
        const words = String(t).replaceAll("_", " ").trim().split(/\s+/);
        chip.textContent = words
          .map((w, idx) => {
            const low = w.toLowerCase();
            if (Object.hasOwn(ACRONYMS, low)) return ACRONYMS[low];
            if (idx > 0 && (low === "of" || low === "and" || low === "the" || low === "to")) return low;
            return low.charAt(0).toUpperCase() + low.slice(1);
          })
          .join(" ");
        tagWrap.append(chip);
      }
      copy.append(tagWrap);
    }

    const actions = document.createElement("div");
    actions.className = "row-inline";
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditProtocolDialog(proto));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-ghost btn-sm text-danger";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", () => {
      const snapshot = proto;
      scheduleUndoableDelete({
        key: `protocol:${proto.id}`,
        label: `"${proto.title}"`,
        deleteUrl: `/api/protocols/${proto.id}`,
        removeLocal: () => {
          state.protocols = (state.protocols || []).filter((x) => x.id !== proto.id);
          if (state.dashboard) state.dashboard.protocols = state.protocols;
          renderProtocolsSection(state.protocols);
        },
        restoreLocal: () => {
          if (!state.protocols.some((x) => x.id === snapshot.id)) {
            state.protocols = [snapshot, ...state.protocols];
          }
          if (state.dashboard) state.dashboard.protocols = state.protocols;
          renderProtocolsSection(state.protocols);
        },
        onCommitted: () => loadAllData(),
      });
    });
    actions.append(editBtn, delBtn);
    head.append(copy, actions);
    card.append(head);

    const bodyText = String(proto.body_md || "").trim();
    if (bodyText) {
      const isLong = bodyText.length > 900 || bodyText.split(/\r?\n/).length > 14;
      if (isLong) {
        const det = document.createElement("details");
        det.className = "protocol-disclosure";
        if (visible.length <= 2) det.open = true;
        const sum = document.createElement("summary");
        sum.textContent = "Protocol steps & notes";
        const body = document.createElement("div");
        body.className = "md-body protocol-body";
        renderMarkdown(body, bodyText);
        det.append(sum, body);
        card.append(det);
      } else {
        const body = document.createElement("div");
        body.className = "md-body protocol-body";
        renderMarkdown(body, bodyText);
        card.append(body);
      }
    }

    listEl.append(card);
  }
}
