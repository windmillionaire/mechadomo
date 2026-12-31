/* Health Tracker — Playbook Tab (Proven Habits, Experiments, Ideas & Protocols) */

import { disableAutofill, renderMarkdown, showToast, tbIcon } from "toolbox-ui";
import { apiJson, loadAllData, scheduleUndoableDelete } from "../api.js";
import { $, addIsoDays, localIsoDate } from "../dom.js";
import { formatHabitTimingLine, formatStatusLabel } from "../format.js";
import { openEditInterventionDialog, openEditProtocolDialog } from "../modals/editors.js";
import { METRIC_LABELS, pendingDeletes, state } from "../state.js";
import { buildDots7d, buildTodayStatusBadge, renderDailyPlaybook, toggleInterventionToday } from "./today.js";

function fmtValWithUnit(val, unit = "") {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  const u = String(unit || "");
  if (!u) return String(val);
  return u.startsWith("/") ? `${val}${u}` : `${val} ${u}`;
}

function deltaToneClass(delta, direction) {
  if (delta === null || delta === undefined || Number(delta) === 0) return "tb-delta-flat";
  const favorable = direction === "lower" ? Number(delta) < 0 : Number(delta) > 0;
  return favorable ? "tb-delta-pos" : "tb-delta-neg";
}

function signalBadgeMeta(conf) {
  if (conf === "strong") return { text: "Strong Signal", cls: "pill-ok" };
  if (conf === "moderate") return { text: "Moderate Signal", cls: "pill-accent" };
  if (conf === "emerging") return { text: "Emerging Signal", cls: "pill-warn" };
  return null;
}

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
    const windowComplete = Number(iv.days_active || 0) >= Number(iv.planned_days || 14);
    const isArchiving = state.playbookArchiveOpenId === iv.id;
    const card = document.createElement("article");
    card.className = `exp-card exp-verdict-card${windowComplete ? " is-window-complete" : ""}`;

    const top = document.createElement("div");
    top.className = "row-between";
    const left = document.createElement("div");
    const titleRow = document.createElement("div");
    titleRow.className = "row-inline";
    const h = document.createElement("strong");
    h.textContent = iv.title;
    titleRow.append(h);

    const dayPill = document.createElement("span");
    dayPill.className = `pill num ${windowComplete ? "pill-ok" : ""}`;
    dayPill.textContent = windowComplete
      ? `Window Complete · Day ${iv.days_active}/${iv.planned_days}`
      : `Day ${iv.days_active}/${iv.planned_days}`;
    titleRow.append(dayPill);

    const sigMeta = signalBadgeMeta(iv.signal_confidence);
    if (sigMeta) {
      const sigPill = document.createElement("span");
      sigPill.className = `pill ${sigMeta.cls}`;
      sigPill.textContent = sigMeta.text;
      titleRow.append(sigPill);
    }

    const stBadge = buildTodayStatusBadge(iv);
    if (stBadge) titleRow.append(stBadge);

    const sub = document.createElement("div");
    sub.className = "muted";
    sub.style.fontSize = "0.84rem";
    sub.textContent = `${iv.rule_text} · Started ${iv.start_date}`;
    const timing = document.createElement("div");
    timing.className = "habit-timing-line";
    timing.textContent = formatHabitTimingLine(iv);
    left.append(titleRow, sub, timing);

    const actions = document.createElement("div");
    actions.className = "row-inline exp-head-controls";

    // Inline baseline window switcher (7d | 14d | 30d) for non-lab trials
    if (!iv.lab_outcome) {
      const baseSeg = document.createElement("div");
      baseSeg.className = "tb-segmented exp-baseline-seg";
      baseSeg.setAttribute("role", "group");
      baseSeg.setAttribute("aria-label", `Baseline window for ${iv.title}`);
      const curBase = Number(iv.baseline_days || 14);
      for (const bd of [7, 14, 30]) {
        const bBtn = document.createElement("button");
        bBtn.type = "button";
        bBtn.setAttribute("aria-pressed", String(curBase === bd));
        const bSpan = document.createElement("span");
        bSpan.textContent = `${bd}d`;
        bBtn.append(bSpan);
        bBtn.title = `Compare against ${bd}-day pre-start baseline`;
        bBtn.addEventListener("click", async () => {
          if (curBase === bd) return;
          try {
            await apiJson(`/api/interventions/${iv.id}`, {
              method: "PATCH",
              body: JSON.stringify({ baseline_days: bd }),
            });
            await loadAllData();
          } catch (err) {
            showToast(`Could not update baseline window: ${err.message}`, { tone: "danger" });
          }
        });
        baseSeg.append(bBtn);
      }
      actions.append(baseSeg);
    }

    const graduateTrial = async () => {
      try {
        const effDelta = iv.adherent_delta ?? iv.delta;
        const nSuffix = iv.adherent_n ? ` on compliant days (n=${iv.adherent_n})` : "";
        const deltaStr = iv.lab_outcome?.delta != null
          ? `${iv.lab_outcome.delta > 0 ? "+" : ""}${iv.lab_outcome.delta}${iv.lab_outcome.unit ? ` ${iv.lab_outcome.unit}` : ""} ${iv.lab_outcome.biomarker}`
          : effDelta !== null && effDelta !== undefined
            ? `${effDelta > 0 ? "+" : ""}${fmtValWithUnit(effDelta, iv.metric_unit)} ${iv.metric_label}${nSuffix}`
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
    };

    const extendTrial = async () => {
      try {
        const baseEnd = iv.planned_end_date && iv.planned_end_date >= localIsoDate() ? iv.planned_end_date : localIsoDate();
        const nextEnd = addIsoDays(baseEnd, 14);
        await apiJson(`/api/interventions/${iv.id}`, {
          method: "PATCH",
          body: JSON.stringify({ planned_end_date: nextEnd }),
        });
        showToast(`Extended "${iv.title}" +14 days (through ${nextEnd})`, { tone: "ok" });
        await loadAllData();
      } catch (err) {
        showToast(`Could not extend experiment: ${err.message}`, { tone: "danger" });
      }
    };

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openEditInterventionDialog(iv));

    if (!windowComplete) {
      const gradBtn = document.createElement("button");
      gradBtn.type = "button";
      gradBtn.className = "btn btn-ok btn-sm";
      gradBtn.textContent = "Keep as Habit";
      gradBtn.addEventListener("click", graduateTrial);

      const archBtn = document.createElement("button");
      archBtn.type = "button";
      archBtn.className = "btn btn-ghost btn-sm text-danger";
      archBtn.textContent = isArchiving ? "Cancel" : "Archive";
      archBtn.addEventListener("click", () => {
        state.playbookArchiveOpenId = isArchiving ? "" : iv.id;
        renderPlaybookTab(state.dashboard?.interventions || [], state.protocols || []);
      });
      actions.append(gradBtn, editBtn, archBtn);
    } else {
      actions.append(editBtn);
    }
    top.append(left, actions);
    card.append(top);

    // Hypothesis callout
    if ((iv.hypothesis || "").trim()) {
      const hypBox = document.createElement("div");
      hypBox.className = "exp-hyp-box";
      const hypLbl = document.createElement("strong");
      hypLbl.textContent = "Hypothesis";
      const hypTxt = document.createElement("span");
      hypTxt.textContent = iv.hypothesis.trim();
      hypBox.append(hypLbl, hypTxt);
      card.append(hypBox);
    }

    // 3-Cell Adherence-Stratified Split Grid (or Pre/Post Lab Bloodwork comparison)
    const splitGrid = document.createElement("div");
    splitGrid.className = "exp-split-grid num";
    const lo = iv.lab_outcome;
    if (lo) {
      const makeCell = (kText, vText, deltaInfo, subText, highlight = false) => {
        const cell = document.createElement("div");
        cell.className = `exp-split-cell${highlight ? " is-highlight" : ""}`;
        const k = document.createElement("span");
        k.className = "exp-split-k";
        k.textContent = kText;
        const v = document.createElement("span");
        v.className = "exp-split-val";
        v.textContent = vText;
        cell.append(k, v);
        if (deltaInfo) {
          const dEl = document.createElement("span");
          dEl.className = `tb-delta ${deltaInfo.cls}`;
          dEl.textContent = deltaInfo.text;
          cell.append(dEl);
        }
        const s = document.createElement("span");
        s.className = "exp-split-sub";
        s.textContent = subText;
        cell.append(s);
        return cell;
      };
      splitGrid.append(
        makeCell(
          `Pre-Start · ${lo.biomarker}`,
          lo.pre_draw ? `${lo.pre_draw.value_text}${lo.unit ? ` ${lo.unit}` : ""}` : "—",
          null,
          lo.pre_draw ? `Draw ${lo.pre_draw.test_date}` : "No pre-start draw logged",
        ),
        makeCell(
          "Latest Post-Start",
          lo.post_draw ? `${lo.post_draw.value_text}${lo.unit ? ` ${lo.unit}` : ""}` : "Pending",
          lo.delta != null
            ? {
                text: `${lo.delta > 0 ? "+" : ""}${lo.delta}${lo.unit ? ` ${lo.unit}` : ""}`,
                cls: lo.improving === true ? "tb-delta-pos" : lo.improving === false ? "tb-delta-neg" : "tb-delta-flat",
              }
            : null,
          lo.post_draw ? `Draw ${lo.post_draw.test_date}` : "Add follow-up lab in Medical",
          lo.improving === true,
        ),
        makeCell(
          "Adherence",
          `${iv.adherence_30d_done}/${iv.adherence_30d_total}d`,
          null,
          `7d: ${iv.adherence_7d_done}/${iv.adherence_7d_total} · Streak ${iv.streak_days}d`,
        ),
      );
    } else {
      const targetDir = iv.target_direction || "higher";
      const makeCell = (kText, val, delta, subText, highlight = false) => {
        const cell = document.createElement("div");
        cell.className = `exp-split-cell${highlight ? " is-highlight" : ""}`;
        const k = document.createElement("span");
        k.className = "exp-split-k";
        k.textContent = kText;
        const v = document.createElement("span");
        v.className = "exp-split-val";
        v.textContent = fmtValWithUnit(val, iv.metric_unit);
        cell.append(k, v);
        if (delta !== null && delta !== undefined) {
          const dEl = document.createElement("span");
          dEl.className = `tb-delta ${deltaToneClass(delta, targetDir)}`;
          dEl.textContent = `${delta > 0 ? "+" : ""}${fmtValWithUnit(delta, iv.metric_unit)} vs. baseline`;
          cell.append(dEl);
        }
        const s = document.createElement("span");
        s.className = "exp-split-sub";
        s.textContent = subText;
        cell.append(s);
        return cell;
      };

      const missedN = Math.max(0, Number(iv.during_n || 0) - Number(iv.adherent_n || 0));
      const allSub = iv.during_n
        ? `n=${iv.during_n} days${missedN > 0 ? ` (incl. ${missedN} missed)` : ""}`
        : "Gathering trial days";
      const compSubParts = [];
      if (iv.adherent_n) compSubParts.push(`n=${iv.adherent_n} compliant days`);
      else compSubParts.push("Check off days to split");
      if (iv.welch_t != null) compSubParts.push(`Welch t = ${iv.welch_t}`);

      const compHighlight =
        iv.adherent_delta != null &&
        ((targetDir === "lower" && iv.adherent_delta < 0) || (targetDir === "higher" && iv.adherent_delta > 0));

      splitGrid.append(
        makeCell(
          `Pre-Start Baseline (${iv.baseline_days || 14}d)`,
          iv.baseline_avg,
          null,
          iv.baseline_n ? `n=${iv.baseline_n} readings` : "No baseline readings yet",
        ),
        makeCell("All Trial Days", iv.during_avg, iv.delta, allSub),
        makeCell("Compliant Days Only", iv.adherent_avg, iv.adherent_delta, compSubParts.join(" · "), compHighlight),
      );
    }
    card.append(splitGrid);

    // Window-complete Verdict Bar OR Inline Archive-with-Note Form
    if (windowComplete || isArchiving) {
      const verdictBar = document.createElement("div");
      verdictBar.className = "exp-verdict-bar";

      if (isArchiving) {
        const form = document.createElement("form");
        form.className = "exp-archive-form";
        form.setAttribute("autocomplete", "off");
        const noteIn = document.createElement("input");
        noteIn.type = "text";
        noteIn.name = "outcome_notes";
        noteIn.required = true;
        noteIn.maxLength = 400;
        noteIn.placeholder = "Why archive? (saved for AI)";
        noteIn.setAttribute("aria-label", `Outcome note for archiving ${iv.title}`);
        disableAutofill(noteIn);

        const cancelBtn = document.createElement("button");
        cancelBtn.type = "button";
        cancelBtn.className = "btn btn-ghost btn-sm";
        cancelBtn.textContent = "Cancel";
        cancelBtn.addEventListener("click", () => {
          state.playbookArchiveOpenId = "";
          renderPlaybookTab(state.dashboard?.interventions || [], state.protocols || []);
        });

        const saveBtn = document.createElement("button");
        saveBtn.type = "submit";
        saveBtn.className = "btn btn-danger-ghost btn-sm";
        saveBtn.textContent = "Save & Archive";

        form.append(noteIn, cancelBtn, saveBtn);
        form.addEventListener("submit", async (e) => {
          e.preventDefault();
          const noteTxt = noteIn.value.trim();
          if (!noteTxt) return;
          saveBtn.disabled = true;
          try {
            await apiJson(`/api/interventions/${iv.id}`, {
              method: "PATCH",
              body: JSON.stringify({ status: "archived", outcome_notes: noteTxt }),
            });
            state.playbookArchiveOpenId = "";
            showToast(`Archived "${iv.title}"`, { tone: "info" });
            await loadAllData();
          } catch (err) {
            saveBtn.disabled = false;
            showToast(`Could not archive experiment: ${err.message}`, { tone: "danger" });
          }
        });
        verdictBar.append(form);
      } else {
        const barRow = document.createElement("div");
        barRow.className = "row-between";
        const barCopy = document.createElement("div");
        const barTitle = document.createElement("strong");
        barTitle.style.fontSize = "0.84rem";
        barTitle.textContent = `${iv.planned_days}-day window complete — record verdict`;
        const barSub = document.createElement("div");
        barSub.className = "muted tiny num";
        const effD = iv.adherent_delta ?? iv.delta;
        const adhPct = iv.adherence_30d_total
          ? Math.round((iv.adherence_30d_done / iv.adherence_30d_total) * 100)
          : null;
        const bits = [];
        if (effD != null) bits.push(`${effD > 0 ? "+" : ""}${fmtValWithUnit(effD, iv.metric_unit)} ${iv.metric_label}`);
        if (adhPct != null) bits.push(`${adhPct}% adherence`);
        barSub.textContent = bits.length ? bits.join(" · ") : "Choose whether to keep, extend, or archive.";
        barCopy.append(barTitle, barSub);

        const barActs = document.createElement("div");
        barActs.className = "row-inline";
        const keepBtn = document.createElement("button");
        keepBtn.type = "button";
        keepBtn.className = "btn btn-ok btn-sm";
        keepBtn.textContent = "Keep as Habit";
        keepBtn.addEventListener("click", graduateTrial);

        const extBtn = document.createElement("button");
        extBtn.type = "button";
        extBtn.className = "btn btn-sm";
        extBtn.textContent = "Extend +14d";
        extBtn.addEventListener("click", extendTrial);

        const archNoteBtn = document.createElement("button");
        archNoteBtn.type = "button";
        archNoteBtn.className = "btn btn-danger-ghost btn-sm";
        archNoteBtn.textContent = "Archive w/ Note";
        archNoteBtn.addEventListener("click", () => {
          state.playbookArchiveOpenId = iv.id;
          renderPlaybookTab(state.dashboard?.interventions || [], state.protocols || []);
        });
        barActs.append(keepBtn, extBtn, archNoteBtn);
        barRow.append(barCopy, barActs);
        verdictBar.append(barRow);
      }
      card.append(verdictBar);
    }

    // 7d dots + adherence footer
    const deltaLine = document.createElement("div");
    deltaLine.className = "habit-meta-row";
    const adhTxt = document.createElement("span");
    adhTxt.className = "muted num";
    adhTxt.style.fontSize = "0.78rem";
    adhTxt.textContent = `7d: ${iv.adherence_7d_done}/${iv.adherence_7d_total} · 30d: ${iv.adherence_30d_done}/${iv.adherence_30d_total} · Streak: ${iv.streak_days}d`;
    deltaLine.append(adhTxt, buildDots7d(iv.recent_dots, iv.id));
    card.append(deltaLine);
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
