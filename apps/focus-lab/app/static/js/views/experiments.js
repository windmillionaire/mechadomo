import { disableAutofill, makeUiIcon, scrollIntoViewSafe } from "toolbox-ui";
import { renderContinuousChart, renderScaleTrendChart } from "../../charts.js";
import { buildTagSignalsPrompt } from "../advisor.js";
import { apiJson } from "../api.js";
import { $, confirmAction, setBtnLabel, showToast } from "../dom.js";
import {
  effortDisplay,
  experimentStatusBadgeClass,
  experimentStatusLabel,
  fmtMetricVal,
  formatClock,
  formatReminderSchedule,
  localDateIso,
  localTimeHHMM,
  prettyShortDate,
  weekdayLetter,
} from "../format.js";
import { buildPendingCheckinMap } from "../offline.js";
import { actions, experimentById, metricByKey, state, tagLabelFor } from "../state.js";

function nextDotCheckinStatus(curStatus) {
  if (!curStatus) return "done";
  if (curStatus === "done") return "partial";
  if (curStatus === "partial") return "skipped";
  return "clear";
}

function todayMetricReadingFor(metric) {
  if (!metric) return null;
  if (metric.type === "scale_1_3" && metric.slot) {
    const pulses = (state.dashboard?.today_pulses || []).filter(
      (p) => !state.pendingDeletes.pulses.has(p.id) && p[metric.slot] != null,
    );
    if (pulses.length) {
      const latest = pulses[0];
      return { value: Number(latest[metric.slot]), timeLabel: latest.time_label || "", source: "manual" };
    }
  }
  const mvs = (state.dashboard?.today_metric_values || []).filter(
    (mv) => !state.pendingDeletes.metricValues.has(mv.id) && mv.metric_key === metric.key,
  );
  const hit = mvs.find((mv) => mv.source !== "health") || mvs[0] || null;
  if (hit) {
    return { value: Number(hit.value_num), timeLabel: "", source: hit.source || "manual" };
  }
  return null;
}

function buildSignalStrip(exp) {
  const imp = exp.impact;
  if (!imp || !imp.label) return null;

  const box = document.createElement("div");
  box.className = `exp-signal-strip is-${imp.status || "gathering"}`;

  const top = document.createElement("div");
  top.className = "exp-signal-top";
  const lbl = document.createElement("strong");
  lbl.className = "exp-signal-label num";
  lbl.textContent = imp.label;
  top.append(lbl);
  box.append(top);

  if (imp.detail) {
    const det = document.createElement("div");
    det.className = "muted tiny num";
    det.textContent = imp.detail;
    box.append(det);
  }

  if (imp.timing_insight?.summary) {
    const ti = document.createElement("div");
    ti.className = "tiny num exp-timing-note";
    ti.textContent = `Timing: ${imp.timing_insight.summary}`;
    box.append(ti);
  }

  if (exp.confounding_note) {
    const cf = document.createElement("div");
    cf.className = "tiny exp-confound-inline";
    cf.textContent = exp.confounding_note;
    box.append(cf);
  }

  return box;
}

/**
 * Builds the inline target-metric quick-log control for a Lever experiment card or Detail view.
 * 1 tap records a 1-3 scale immediately (with Undo toast); continuous metrics show a clean
 * Health synced pill or compact numeric stepper.
 */
function buildInlineMetricControl(exp) {
  if (exp.kind === "tactic") return null;
  const metric = exp.target_metric_spec || metricByKey(exp.target_metric);
  if (!metric) return null;

  const wrap = document.createElement("div");
  wrap.className = "inline-metric-row";

  const head = document.createElement("div");
  head.className = "inline-metric-head";

  const lblWrap = document.createElement("div");
  lblWrap.className = "metric-label-wrap";
  const lbl = document.createElement("span");
  lbl.className = "tiny muted inline-metric-label";
  lbl.textContent = metric.label;
  lblWrap.append(lbl);

  if (Number(metric.lag_days) >= 1) {
    const lag = document.createElement("span");
    lag.className = "muted tiny";
    lag.textContent = "Next AM";
    lblWrap.append(lag);
  }
  if (metric.source === "health") {
    const hb = document.createElement("span");
    hb.className = "badge badge-accent";
    hb.textContent = "Health";
    lblWrap.append(hb);
  }

  const reading = todayMetricReadingFor(metric);
  head.append(lblWrap);
  if (reading && metric.type === "scale_1_3") {
    const rec = document.createElement("span");
    rec.className = "muted tiny num";
    const valLbl = metric.options?.[String(reading.value)] || String(reading.value);
    const tTxt = reading.timeLabel ? ` at ${formatClock(reading.timeLabel)}` : "";
    rec.textContent = `Today: ${valLbl}${tTxt}`;
    head.append(rec);
  }
  wrap.append(head);

  if (metric.type === "scale_1_3") {
    const seg = document.createElement("div");
    seg.className = "seg-row";
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-label", `Record ${metric.label}`);
    for (const k of ["1", "2", "3"]) {
      const n = Number(k);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "seg-btn";
      btn.setAttribute("aria-pressed", String(reading?.value === n));
      btn.textContent = metric.options?.[k] || k;
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        actions.recordQuickScaleMetric(metric, n);
      });
      seg.append(btn);
    }
    wrap.append(seg);
  } else {
    // Continuous number metric: Health-synced read-only pill (with Refresh/Override) OR compact stepper
    const ctrl = document.createElement("div");
    ctrl.className = "number-metric-ctrl";

    const renderStepper = (initialVal = "") => {
      ctrl.replaceChildren();
      const step = Number(metric.step || 0.5);
      const minusBtn = document.createElement("button");
      minusBtn.type = "button";
      minusBtn.className = "btn btn-secondary btn-sm num-step-btn";
      minusBtn.setAttribute("aria-label", `Decrease ${metric.label}`);
      minusBtn.textContent = "−";

      const inp = disableAutofill(document.createElement("input"));
      inp.type = "number";
      inp.className = "num-metric-input num";
      inp.step = String(step);
      if (metric.min_val != null) inp.min = String(metric.min_val);
      if (metric.max_val != null) inp.max = String(metric.max_val);
      inp.placeholder = metric.unit ? `0 ${metric.unit}` : "0";
      inp.setAttribute("aria-label", `${metric.label} value`);
      inp.value = initialVal;

      const plusBtn = document.createElement("button");
      plusBtn.type = "button";
      plusBtn.className = "btn btn-secondary btn-sm num-step-btn";
      plusBtn.setAttribute("aria-label", `Increase ${metric.label}`);
      plusBtn.textContent = "+";

      const bump = (delta) => {
        const base = inp.value !== "" ? Number(inp.value) : metric.unit === "hrs" ? 7.0 : 0;
        const next = Math.max(
          Number(metric.min_val ?? 0),
          Math.min(Number(metric.max_val ?? 999), Math.round((base + delta) * 100) / 100),
        );
        inp.value = String(next);
      };
      minusBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        bump(-step);
      });
      plusBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        bump(step);
      });

      const saveBtn = document.createElement("button");
      saveBtn.type = "button";
      saveBtn.className = "btn btn-secondary btn-sm";
      setBtnLabel(saveBtn, "Record");
      saveBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        actions.recordQuickNumberMetric(metric, inp.value);
      });

      ctrl.append(minusBtn, inp, plusBtn);
      if (metric.unit) {
        const u = document.createElement("span");
        u.className = "muted tiny";
        u.textContent = metric.unit;
        ctrl.append(u);
      }
      ctrl.append(saveBtn);

      if (metric.source === "health" && !reading) {
        const syncBtn = document.createElement("button");
        syncBtn.type = "button";
        syncBtn.className = "inline-link-btn";
        syncBtn.textContent = "Sync Health";
        syncBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          actions.syncHealthNow(syncBtn);
        });
        ctrl.append(syncBtn);
      }
    };

    if (metric.source === "health" && reading) {
      const valPill = document.createElement("span");
      valPill.className = "health-synced-pill num";
      valPill.textContent = fmtMetricVal(reading.value, metric);

      const syncBtn = document.createElement("button");
      syncBtn.type = "button";
      syncBtn.className = "btn btn-ghost btn-sm";
      setBtnLabel(syncBtn, "Refresh");
      syncBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        actions.syncHealthNow(syncBtn);
      });

      const ovBtn = document.createElement("button");
      ovBtn.type = "button";
      ovBtn.className = "inline-link-btn";
      ovBtn.textContent = "Override";
      ovBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        renderStepper(String(reading.value));
      });
      ctrl.append(valPill, syncBtn, ovBtn);
    } else {
      renderStepper(reading ? String(reading.value) : "");
    }

    wrap.append(ctrl);
  }

  return wrap;
}

function buildCheckinControls(exp, { includeDots = false, includeReviewBtn = true } = {}) {
  const todayIso = localDateIso();
  const pendingCheckinByKey = buildPendingCheckinMap();
  const isTactic = exp.kind === "tactic";

  const queuedToday = pendingCheckinByKey.get(`${exp.id}:${todayIso}`);
  const effectiveStatus =
    queuedToday !== undefined
      ? queuedToday === "clear"
        ? ""
        : queuedToday
      : exp.today_status;
  const todayHelpful = exp.today_helpful || "";
  const todayTime = exp.today_time || "";

  const checkRow = document.createElement("div");
  checkRow.className = "exp-check-row";

  const pair = document.createElement("div");
  pair.className = "exp-btn-pair";

  if (isTactic) {
    const opts = [
      ["helped", "Helped", "btn-primary"],
      ["meh", "Meh", "btn-partial-active"],
      ["not_really", "Didn't", "btn-secondary"],
    ];
    for (const [val, label, activeCls] of opts) {
      const isActive = effectiveStatus === "done" && todayHelpful === val;
      const b = document.createElement("button");
      b.type = "button";
      b.className = isActive ? `btn ${activeCls} btn-sm` : "btn btn-secondary btn-sm";
      b.setAttribute("aria-pressed", String(isActive));
      setBtnLabel(b, label, { icon: isActive ? "check" : "" });
      b.addEventListener("click", (ev) => {
        ev.stopPropagation();
        actions.toggleExperimentCheckin(exp.id, isActive ? "clear" : "done", {
          dateOverride: todayIso,
          helpful: isActive ? "" : val,
        });
      });
      pair.append(b);
    }

    const skipBtn = document.createElement("button");
    skipBtn.type = "button";
    skipBtn.className =
      effectiveStatus === "skipped" ? "btn btn-secondary btn-sm" : "btn btn-ghost btn-sm";
    skipBtn.setAttribute("aria-pressed", String(effectiveStatus === "skipped"));
    setBtnLabel(skipBtn, effectiveStatus === "skipped" ? "Skipped" : "Skip");
    skipBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      actions.toggleExperimentCheckin(exp.id, effectiveStatus === "skipped" ? "clear" : "skipped", {
        dateOverride: todayIso,
      });
    });
    pair.append(skipBtn);
  } else {
    const doneBtn = document.createElement("button");
    doneBtn.type = "button";
    doneBtn.className =
      effectiveStatus === "done" ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";
    doneBtn.setAttribute("aria-pressed", String(effectiveStatus === "done"));
    setBtnLabel(doneBtn, "Done today", { icon: effectiveStatus === "done" ? "check" : "" });
    doneBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      actions.toggleExperimentCheckin(exp.id, effectiveStatus === "done" ? "clear" : "done", {
        dateOverride: todayIso,
        loggedTime: exp.track_time ? todayTime || localTimeHHMM() : "",
      });
    });

    const partialBtn = document.createElement("button");
    partialBtn.type = "button";
    partialBtn.className =
      effectiveStatus === "partial" ? "btn btn-partial-active btn-sm" : "btn btn-secondary btn-sm";
    partialBtn.setAttribute("aria-pressed", String(effectiveStatus === "partial"));
    setBtnLabel(partialBtn, "Partial", { icon: effectiveStatus === "partial" ? "check" : "" });
    partialBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      actions.toggleExperimentCheckin(exp.id, effectiveStatus === "partial" ? "clear" : "partial", {
        dateOverride: todayIso,
        loggedTime: exp.track_time ? todayTime || localTimeHHMM() : "",
      });
    });

    const skipBtn = document.createElement("button");
    skipBtn.type = "button";
    skipBtn.className =
      effectiveStatus === "skipped" ? "btn btn-secondary btn-sm" : "btn btn-ghost btn-sm";
    skipBtn.setAttribute("aria-pressed", String(effectiveStatus === "skipped"));
    setBtnLabel(skipBtn, effectiveStatus === "skipped" ? "Skipped" : "Skip");
    skipBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      actions.toggleExperimentCheckin(exp.id, effectiveStatus === "skipped" ? "clear" : "skipped", {
        dateOverride: todayIso,
      });
    });

    pair.append(doneBtn, partialBtn, skipBtn);

    if (exp.track_time && (effectiveStatus === "done" || effectiveStatus === "partial")) {
      const timeWrap = document.createElement("label");
      timeWrap.className = "time-pill-wrap";
      const tLbl = document.createElement("span");
      tLbl.className = "muted tiny";
      tLbl.textContent = "at";
      const tInp = disableAutofill(document.createElement("input"));
      tInp.type = "time";
      tInp.className = "time-pill-input num";
      tInp.value = todayTime || localTimeHHMM();
      tInp.setAttribute("aria-label", `Time for ${exp.title}`);
      tInp.addEventListener("click", (ev) => ev.stopPropagation());
      tInp.addEventListener("change", () => {
        actions.toggleExperimentCheckin(exp.id, effectiveStatus, {
          dateOverride: todayIso,
          loggedTime: tInp.value,
        });
      });
      timeWrap.append(tLbl, tInp);
      pair.append(timeWrap);
    }
  }

  if (includeReviewBtn && exp.ready_for_verdict) {
    const verdictBtn = document.createElement("button");
    verdictBtn.type = "button";
    verdictBtn.className = "btn btn-warm btn-sm";
    setBtnLabel(verdictBtn, "Review");
    verdictBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      actions.openVerdictDialog(exp);
    });
    pair.append(verdictBtn);
  }

  checkRow.append(pair);

  if (includeDots) {
    const dots = document.createElement("div");
    dots.className = "dot-strip";
    dots.setAttribute("role", "group");
    dots.setAttribute("aria-label", `${exp.title} last 7 days check-ins`);
    for (const d of exp.recent_dates || []) {
      const qDot = pendingCheckinByKey.get(`${exp.id}:${d.date}`);
      const st = qDot !== undefined ? (qDot === "clear" ? "" : qDot) : d.status || "";
      const nextSt = nextDotCheckinStatus(st);

      const dotBtn = document.createElement("button");
      dotBtn.type = "button";
      dotBtn.className = `day-dot-btn${d.date === todayIso ? " is-selected" : ""}`;
      const statusText = st || "unlogged";
      const nextText = nextSt === "clear" ? "clear" : nextSt;
      dotBtn.title = `${prettyShortDate(d.date)}: ${statusText} (click to set ${nextText})`;
      dotBtn.setAttribute(
        "aria-label",
        `${prettyShortDate(d.date)}: ${statusText}. Activate to mark ${nextText}.`,
      );
      dotBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        actions.toggleExperimentCheckin(exp.id, nextSt, { dateOverride: d.date });
      });

      const dot = document.createElement("span");
      dot.className = `day-dot ${st}`.trim();
      dot.setAttribute("aria-hidden", "true");
      const dayLbl = document.createElement("span");
      dayLbl.className = "day-dot-label";
      dayLbl.setAttribute("aria-hidden", "true");
      dayLbl.textContent = weekdayLetter(d.date);
      dotBtn.append(dot, dayLbl);
      dots.append(dotBtn);
    }
    checkRow.append(dots);
  }

  return checkRow;
}

function buildProgressBar(exp) {
  const isTactic = exp.kind === "tactic";
  const progWrap = document.createElement("div");
  progWrap.className = "exp-progress-wrap";
  const progHead = document.createElement("div");
  progHead.className = "exp-progress-head num";
  const progLeft = document.createElement("span");
  const targetDays = Math.max(1, Number(exp.target_days) || 7);
  const cycleDone = Number(exp.cycle_done) || 0;
  const cyclePartial = Number(exp.cycle_partial) || 0;
  progLeft.textContent = isTactic
    ? `Used ${cycleDone} of ${targetDays} days`
    : cyclePartial > 0
      ? `${cycleDone}/${targetDays} done (${cyclePartial} partial)`
      : `${cycleDone}/${targetDays} done`;

  const progRight = document.createElement("span");
  const rightBits = [];
  if ((exp.current_streak || 0) > 0) rightBits.push(`${exp.current_streak}d streak`);
  if ((exp.days_remaining ?? 0) > 0) rightBits.push(`${exp.days_remaining}d left`);
  else rightBits.push("Trial window complete");
  progRight.textContent = rightBits.join(" · ");
  progHead.append(progLeft, progRight);

  const progBar = document.createElement("div");
  progBar.className = "tb-progress exp-progress";
  progBar.setAttribute("role", "progressbar");
  progBar.setAttribute("aria-valuemin", "0");
  progBar.setAttribute("aria-valuemax", String(targetDays));
  progBar.setAttribute("aria-valuenow", String(Math.min(cycleDone, targetDays)));
  progBar.setAttribute("aria-label", `${exp.title}: ${cycleDone} of ${targetDays} days done`);
  const progFill = document.createElement("span");
  progFill.className = "tb-progress-fill exp-progress-fill";
  progFill.style.setProperty("--progress", String(Math.max(0, Math.min(1, cycleDone / targetDays))));
  progBar.append(progFill);
  progWrap.append(progHead, progBar);
  return progWrap;
}

function buildKindBadge(exp) {
  const b = document.createElement("span");
  b.className = "badge";
  if (exp.kind === "tactic") {
    b.textContent = "Tactic";
  } else {
    const tm = exp.target_metric_spec || metricByKey(exp.target_metric);
    const tLabel = exp.target_metric_label || tm?.label || "";
    const lagTag = tm && Number(tm.lag_days) >= 1 ? " (+1d)" : "";
    b.textContent = tLabel ? `Lever · ${tLabel}${lagTag}` : "Lever";
  }
  return b;
}

export async function quickUpdateExperiment(
  expId,
  updates,
  { toastMessage = "Updated", onSuccess = null } = {},
) {
  try {
    await apiJson(`/api/experiments/${encodeURIComponent(expId)}`, {
      method: "PATCH",
      body: JSON.stringify(updates),
    });
    showToast(toastMessage, { tone: "ok" });
    await actions.loadDashboard();
    if (typeof onSuccess === "function") onSuccess();
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

function renderRotateReady() {
  const box = $("rotate-ready-container");
  if (!box) return;
  box.replaceChildren();
  const ready = state.dashboard?.analytics?.rotate_ready || [];
  if (!ready.length) {
    box.hidden = true;
    return;
  }
  box.hidden = false;

  for (const exp of ready) {
    const card = document.createElement("div");
    card.className = "exp-active-card rotate-ready-card is-needs-action";

    const head = document.createElement("div");
    head.className = "exp-card-head";
    const titleRow = document.createElement("div");
    titleRow.className = "exp-title-row";
    const h = document.createElement("h2");
    h.className = "exp-title";
    h.textContent = exp.title;
    const b = document.createElement("span");
    b.className = "badge badge-warn";
    b.textContent = "Ready to retest";
    titleRow.append(h, b);
    head.append(titleRow);

    const foot = document.createElement("div");
    foot.className = "rotate-ready-foot";
    const p = document.createElement("p");
    p.className = "exp-rule";
    p.textContent = exp.verdict_note || exp.rule_text;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-warm btn-sm";
    setBtnLabel(btn, `Run again (${exp.target_days || 7}d)`);
    btn.addEventListener("click", async () => {
      await quickUpdateExperiment(
        exp.id,
        { status: "active", start_date: localDateIso() },
        {
          toastMessage: `Started "${exp.title}"`,
          onSuccess: () => actions.openExperimentDetail(exp.id),
        },
      );
    });
    foot.append(p, btn);
    card.append(head, foot);
    box.append(card);
  }
}

function renderTodayCheckinStrip() {
  const box = $("today-checkin-strip");
  if (!box) return;
  box.replaceChildren();
  const log = state.dashboard?.today_log;
  const sameDay = log && String(log.local_date || "").slice(0, 10) === state.selectedDate;
  const noteText = sameDay ? String(log.note || "").trim() : "";
  const tags = sameDay && Array.isArray(log.context_tags) ? log.context_tags : [];
  if (!noteText && !tags.length) {
    box.hidden = true;
    return;
  }
  box.hidden = false;

  const head = document.createElement("div");
  head.className = "moment-head";
  const left = document.createElement("div");
  left.className = "moment-top";
  const badge = document.createElement("span");
  badge.className = "badge badge-accent";
  badge.textContent = "Today's Check-In";
  left.append(badge);
  if (tags.length) {
    const tagsTxt = document.createElement("span");
    tagsTxt.className = "muted tiny";
    tagsTxt.textContent = tags.map(tagLabelFor).join(" · ");
    left.append(tagsTxt);
  }
  const editBtn = document.createElement("button");
  editBtn.type = "button";
  editBtn.className = "btn btn-ghost btn-sm";
  setBtnLabel(editBtn, "Edit");
  editBtn.addEventListener("click", () => actions.openDailyCheckinDialog());
  head.append(left, editBtn);
  box.append(head);

  if (noteText) {
    const p = document.createElement("p");
    p.className = "moment-note";
    p.textContent = noteText;
    box.append(p);
  }
}

function renderEmptyExperimentsStarter(grid) {
  const card = document.createElement("section");
  card.className = "card empty-starter-card stack-sm";

  const h = document.createElement("h2");
  h.textContent = "What do you want to improve?";
  const p = document.createElement("p");
  p.className = "muted tiny";
  p.textContent = "Pick an area or describe your goal — AI will design a simple N-of-1 trial with the right metric and lag.";

  const row = document.createElement("div");
  row.className = "chip-row";
  const starters = [
    ["focus", "Focus & attention"],
    ["sleep", "Better sleep"],
    ["energy", "Afternoon energy"],
    ["custom", "Something else"],
  ];
  for (const [key, label] of starters) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn btn-secondary btn-sm";
    setBtnLabel(b, label);
    b.addEventListener("click", () => actions.openDesignWizardDialog({ presetHint: key }));
    row.append(b);
  }

  card.append(h, p, row);
  grid.append(card);
}

// ── VIEW 1: EXPERIMENTS LIST (with Inline 2-Tap Check-Ins) ───────────────────

export function renderExperimentsView() {
  renderRotateReady();
  renderTodayCheckinStrip();

  const grid = $("experiments-grid");
  if (!grid) return;
  grid.replaceChildren();

  const allExps = (state.dashboard?.analytics?.experiments || []).filter(
    (e) => e.status !== "playbook",
  );
  const filtered = allExps.filter(
    (e) => state.experimentsFilter === "all" || e.status === state.experimentsFilter,
  );

  if (!filtered.length) {
    if (state.experimentsFilter === "active" || state.experimentsFilter === "all") {
      renderEmptyExperimentsStarter(grid);
    } else {
      const card = document.createElement("section");
      card.className = "card";
      const p = document.createElement("p");
      p.className = "muted small-note";
      const labelMap = { shelved: "Paused", archived: "Archived" };
      p.textContent = `No ${labelMap[state.experimentsFilter]?.toLowerCase() || ""} experiments yet.`;
      card.append(p);
      grid.append(card);
    }
    return;
  }

  const todayIso = localDateIso();
  const pendingCheckinByKey = buildPendingCheckinMap();
  // Avoid repeating the exact same inline metric control if two active levers share one target metric
  const renderedMetricKeys = new Set();

  for (const exp of filtered) {
    if (exp.status === "active") {
      const isTactic = exp.kind === "tactic";
      const queuedToday = pendingCheckinByKey.get(`${exp.id}:${todayIso}`);
      const effectiveStatus =
        queuedToday !== undefined
          ? queuedToday === "clear"
            ? ""
            : queuedToday
          : exp.today_status;
      const needsCheckin = !effectiveStatus;
      const needsAction = needsCheckin || Boolean(exp.ready_for_verdict);

      const card = document.createElement("article");
      card.className = needsAction ? "exp-active-card is-needs-action" : "exp-active-card";

      const head = document.createElement("div");
      head.className = "exp-card-head";

      const titleRow = document.createElement("div");
      titleRow.className = "exp-title-row";

      const openTitleBtn = document.createElement("button");
      openTitleBtn.type = "button";
      openTitleBtn.className = "exp-title-link";
      openTitleBtn.textContent = exp.title;
      openTitleBtn.addEventListener("click", () => actions.openExperimentDetail(exp.id));
      titleRow.append(openTitleBtn);

      if (exp.ready_for_verdict) {
        const bRev = document.createElement("span");
        bRev.className = "badge badge-warn";
        bRev.textContent = "Ready to review";
        titleRow.append(bRev);
      } else if (needsCheckin) {
        const bChk = document.createElement("span");
        bChk.className = "badge badge-warn";
        bChk.textContent = isTactic ? "Try today" : "Check in today";
        titleRow.append(bChk);
      }
      if ((exp.overlaps || []).length > 0) {
        const bOv = document.createElement("span");
        bOv.className = "badge overlap-chip";
        bOv.textContent = "Overlap";
        bOv.title = exp.confounding_note || "Overlaps another active experiment";
        titleRow.append(bOv);
      }

      const meta = document.createElement("div");
      meta.className = "exp-meta-row";
      meta.append(buildKindBadge(exp));

      const dayB = document.createElement("span");
      dayB.className = "badge badge-accent num";
      dayB.textContent = `Day ${exp.elapsed_days}/${exp.target_days}`;
      meta.append(dayB);

      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "btn btn-ghost btn-sm exp-card-open-btn";
      const openLbl = document.createElement("span");
      openLbl.textContent = "Chart";
      openBtn.append(openLbl, makeUiIcon("arrow-right", "ui-icon-sm"));
      openBtn.addEventListener("click", () => actions.openExperimentDetail(exp.id));
      meta.append(openBtn);

      head.append(titleRow, meta);

      const rule = document.createElement("p");
      rule.className = "exp-rule";
      rule.textContent = exp.rule_text;

      card.append(head, rule, buildProgressBar(exp), buildCheckinControls(exp, { includeDots: false }));

      // Inline quick-log metric right on the card (skip duplicate control if another active card already rendered it above)
      if (!isTactic && exp.target_metric && !renderedMetricKeys.has(exp.target_metric)) {
        const mCtrl = buildInlineMetricControl(exp);
        if (mCtrl) {
          renderedMetricKeys.add(exp.target_metric);
          card.append(mCtrl);
        }
      }

      const signalStrip = buildSignalStrip(exp);
      if (signalStrip) card.append(signalStrip);

      grid.append(card);
    } else {
      // Paused / Archived experiment card
      const card = document.createElement("article");
      card.className = "card stack-xs";

      const head = document.createElement("div");
      head.className = "exp-card-head";
      const titleBtn = document.createElement("button");
      titleBtn.type = "button";
      titleBtn.className = "exp-title-link";
      titleBtn.textContent = exp.title;
      titleBtn.addEventListener("click", () => actions.openExperimentDetail(exp.id));

      const badges = document.createElement("div");
      badges.className = "exp-meta-row";
      const sb = document.createElement("span");
      sb.className = experimentStatusBadgeClass(exp.status);
      sb.textContent = experimentStatusLabel(exp.status);
      badges.append(sb, buildKindBadge(exp));
      head.append(titleBtn, badges);

      const rule = document.createElement("p");
      rule.className = "muted tiny";
      rule.textContent = exp.rule_text;
      card.append(head, rule);

      if (exp.verdict_note) {
        const vn = document.createElement("div");
        vn.className = "tiny";
        vn.textContent = `Takeaway: ${exp.verdict_note}`;
        card.append(vn);
      }

      const rowActions = document.createElement("div");
      rowActions.className = "playbook-actions";

      const reBtn = document.createElement("button");
      reBtn.type = "button";
      reBtn.className = "btn btn-secondary btn-sm";
      setBtnLabel(reBtn, `Run again (${exp.target_days || 7}d)`);
      reBtn.addEventListener("click", () =>
        quickUpdateExperiment(
          exp.id,
          { status: "active", start_date: localDateIso() },
          {
            toastMessage: `Started "${exp.title}"`,
            onSuccess: () => actions.openExperimentDetail(exp.id),
          },
        ),
      );
      rowActions.append(reBtn);

      const keepBtn = document.createElement("button");
      keepBtn.type = "button";
      keepBtn.className = "btn btn-ghost btn-sm";
      setBtnLabel(keepBtn, "Move to Habits");
      keepBtn.addEventListener("click", () =>
        quickUpdateExperiment(exp.id, { status: "playbook" }, { toastMessage: `Moved "${exp.title}" to Habits` }),
      );
      rowActions.append(keepBtn);

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-sm";
      setBtnLabel(editBtn, "Edit");
      editBtn.addEventListener("click", () => actions.openEditExperimentDialog(exp));
      rowActions.append(editBtn);

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-danger-ghost btn-sm";
      setBtnLabel(delBtn, "Delete");
      delBtn.addEventListener("click", async () => {
        const ok = await confirmAction({
          title: "Delete experiment?",
          body: `Permanently delete "${exp.title}" and its check-ins?`,
          confirmLabel: "Delete",
          danger: true,
        });
        if (!ok) return;
        try {
          await apiJson(`/api/experiments/${encodeURIComponent(exp.id)}`, { method: "DELETE" });
          showToast(`Deleted "${exp.title}"`, { tone: "warm" });
          await actions.loadDashboard();
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      });
      rowActions.append(delBtn);

      card.append(rowActions);
      grid.append(card);
    }
  }
}

// ── MASTER -> DETAIL VIEW: SINGLE EXPERIMENT WORKBENCH ───────────────────────

export function renderDetailView() {
  const exp = experimentById(state.activeExperimentId);
  if (!exp) return;

  const analytics = state.dashboard?.analytics;
  const linkedRem = (state.reminders || []).find((r) => r.target_id === exp.id) || null;
  const metric = exp.target_metric_spec || metricByKey(exp.target_metric);

  // 1) Header actions (Remind, Review, Edit, Archive/Pause, Delete)
  const actsBox = $("detail-header-actions");
  if (actsBox) {
    actsBox.replaceChildren();

    const remBtn = document.createElement("button");
    remBtn.type = "button";
    if (linkedRem) {
      remBtn.className = linkedRem.enabled
        ? "btn btn-reminder-active btn-sm"
        : "btn btn-secondary btn-sm";
      const lbl = linkedRem.enabled
        ? formatReminderSchedule(linkedRem, { compact: true })
        : `${formatClock(linkedRem.time_hhmm)} (paused)`;
      setBtnLabel(remBtn, lbl, { icon: "bell" });
    } else {
      remBtn.className = "btn btn-secondary btn-sm";
      setBtnLabel(remBtn, "Remind", { icon: "bell" });
    }
    remBtn.addEventListener("click", () =>
      actions.openReminderDialog({
        targetType: "experiment",
        targetId: exp.id,
        title: exp.title,
        body: exp.rule_text || "",
        url: `/#tab=experiments&exp=${exp.id}`,
        existingReminder: linkedRem,
      }),
    );
    actsBox.append(remBtn);

    const revBtn = document.createElement("button");
    revBtn.type = "button";
    if (exp.status === "active") {
      revBtn.className = exp.ready_for_verdict ? "btn btn-warm btn-sm" : "btn btn-ghost btn-sm";
      setBtnLabel(revBtn, exp.ready_for_verdict ? "Review" : "End early");
    } else {
      revBtn.className = "btn btn-secondary btn-sm";
      setBtnLabel(revBtn, "Edit review");
    }
    revBtn.addEventListener("click", () => actions.openVerdictDialog(exp));
    actsBox.append(revBtn);

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    setBtnLabel(editBtn, "Edit");
    editBtn.addEventListener("click", () => actions.openEditExperimentDialog(exp));
    actsBox.append(editBtn);

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger-ghost btn-sm";
    setBtnLabel(delBtn, "Delete");
    delBtn.addEventListener("click", async () => {
      const ok = await confirmAction({
        title: "Delete experiment?",
        body: `Permanently delete "${exp.title}" and its check-ins?`,
        confirmLabel: "Delete",
        danger: true,
      });
      if (!ok) return;
      try {
        await apiJson(`/api/experiments/${encodeURIComponent(exp.id)}`, { method: "DELETE" });
        showToast(`Deleted "${exp.title}"`, { tone: "warm" });
        actions.switchView("experiments");
        await actions.loadDashboard();
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });
    actsBox.append(delBtn);
  }

  // 2) Summary + Inline Check-In + 7d Dots + Signal
  const sumCard = $("detail-summary-card");
  if (sumCard) {
    sumCard.replaceChildren();

    const head = document.createElement("div");
    head.className = "exp-card-head";
    const titleRow = document.createElement("div");
    titleRow.className = "exp-title-row";
    const h = document.createElement("h1");
    h.className = "card-title-lg";
    h.textContent = exp.title;
    titleRow.append(h);

    const meta = document.createElement("div");
    meta.className = "exp-meta-row";
    const stB = document.createElement("span");
    stB.className = experimentStatusBadgeClass(exp.status);
    stB.textContent =
      exp.status === "active"
        ? `Day ${exp.elapsed_days} of ${exp.target_days}`
        : experimentStatusLabel(exp.status);
    meta.append(stB, buildKindBadge(exp));
    const effB = document.createElement("span");
    effB.className = "badge";
    effB.textContent = effortDisplay(exp.effort || exp.lift);
    meta.append(effB);
    head.append(titleRow, meta);

    const rule = document.createElement("p");
    rule.className = "exp-rule";
    rule.textContent = exp.rule_text;

    sumCard.append(head, rule);
    if (exp.why_it_helps) {
      const why = document.createElement("p");
      why.className = "muted tiny";
      why.textContent = exp.why_it_helps;
      sumCard.append(why);
    }

    sumCard.append(buildProgressBar(exp));
    if (exp.status === "active") {
      sumCard.append(buildCheckinControls(exp, { includeDots: true, includeReviewBtn: false }));
      const mCtrl = buildInlineMetricControl(exp);
      if (mCtrl) sumCard.append(mCtrl);
    }

    const sig = buildSignalStrip(exp);
    if (sig) sumCard.append(sig);
  }

  // 3) Confounding Warning Banner (whenever overlapping concurrent experiments exist)
  const cfBox = $("detail-confounding-banner");
  if (cfBox) {
    cfBox.replaceChildren();
    const overlaps = exp.overlaps || [];
    if (!overlaps.length) {
      cfBox.hidden = true;
    } else {
      cfBox.hidden = false;
      const strong = document.createElement("strong");
      strong.className = "tiny";
      strong.textContent = "Potential confounding: ";
      const txt = document.createElement("span");
      txt.className = "tiny";
      txt.textContent = exp.confounding_note || "Another trial ran during the same dates.";
      cfBox.append(strong, txt);

      const jumpRow = document.createElement("div");
      jumpRow.className = "chip-row compact-chips";
      for (const ov of overlaps) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "chip-btn chip-btn-xs";
        b.textContent = ov.shared_days > 0 ? `${ov.title} (${ov.shared_days}d overlap)` : ov.title;
        b.addEventListener("click", () => actions.openExperimentDetail(ov.id));
        jumpRow.append(b);
      }
      cfBox.append(jumpRow);
    }
  }

  // 4) Outcome Trend Chart (with lag-shifted trial overlay + confounding overlap ticks!)
  const chartCard = $("detail-chart-card");
  const chartWrap = $("detail-chart-wrap");
  const chartTitle = $("detail-chart-title");
  const chartSub = $("detail-chart-sub");
  const syncBtn = $("detail-sync-health-btn");
  if (chartCard && chartWrap) {
    const allSeries = analytics?.metric_series || [];
    const targetSeries =
      (metric && allSeries.find((ms) => ms.key === metric.key)) || allSeries[0] || null;
    if (exp.kind === "tactic" || !targetSeries) {
      chartCard.hidden = true;
    } else {
      chartCard.hidden = false;
      if (chartTitle) {
        chartTitle.textContent = targetSeries.unit
          ? `${targetSeries.label} (${targetSeries.unit})`
          : `${targetSeries.label} Trend`;
      }
      if (chartSub) {
        const bits = [];
        if (Number(targetSeries.lag_days) >= 1) bits.push("Next-morning (+1d lag)");
        if (targetSeries.source === "health") bits.push("Synced from Health");
        if ((exp.overlap_dates || []).length) bits.push("Amber dots mark concurrent trial overlaps");
        chartSub.textContent = bits.join(" · ") || "Shaded days mark check-ins for this trial.";
      }
      if (syncBtn) {
        syncBtn.hidden = !(state.healthBridgeConfigured && targetSeries.source === "health");
      }
      if (targetSeries.type === "scale_1_3") {
        renderScaleTrendChart(chartWrap, [targetSeries], state.windowDays, {
          overlayExperiment: exp,
          overlapDates: exp.overlap_dates || [],
        });
      } else {
        renderContinuousChart(chartWrap, targetSeries, {
          overlayExperiment: exp,
          overlapDates: exp.overlap_dates || [],
        });
      }
    }
  }

  // 5) Recent Check-Ins & Paired Outcomes
  const ciList = $("detail-checkins-list");
  const ciMeta = $("detail-checkins-meta");
  if (ciList) {
    ciList.replaceChildren();
    const rows = exp.recent_checkins || [];
    if (ciMeta) {
      ciMeta.textContent = rows.length ? `${rows.length} logged` : "";
    }
    if (!rows.length) {
      const p = document.createElement("p");
      p.className = "muted small-note";
      p.textContent = "No check-ins yet. Tap Done or Helped above to log your first day.";
      ciList.append(p);
    } else {
      const overlapSet = new Set(exp.overlap_dates || []);
      for (const r of rows) {
        const row = document.createElement("div");
        row.className = "checkin-log-row";

        const left = document.createElement("div");
        left.className = "exp-meta-row";
        const dt = document.createElement("strong");
        dt.className = "tiny num";
        dt.textContent = prettyShortDate(r.date);
        left.append(dt);

        const stBadge = document.createElement("span");
        stBadge.className =
          r.status === "done"
            ? "badge badge-ok"
            : r.status === "partial"
              ? "badge badge-accent"
              : "badge";
        if (exp.kind === "tactic" && r.helpful) {
          stBadge.textContent =
            r.helpful === "helped" ? "Helped" : r.helpful === "meh" ? "Meh" : "Didn't";
        } else {
          stBadge.textContent =
            r.status === "done" ? "Done" : r.status === "partial" ? "Partial" : "Skipped";
        }
        left.append(stBadge);

        if (r.logged_time) {
          const tm = document.createElement("span");
          tm.className = "muted tiny num";
          tm.textContent = formatClock(r.logged_time);
          left.append(tm);
        }
        if (overlapSet.has(r.date)) {
          const ov = document.createElement("span");
          ov.className = "badge overlap-chip";
          ov.textContent = "Overlap";
          left.append(ov);
        }

        const right = document.createElement("span");
        right.className = "muted tiny num";
        if (exp.kind === "lever" && metric && r.paired_value != null) {
          const lagPrefix = Number(metric.lag_days) >= 1 ? "Next AM: " : "";
          right.textContent = `${lagPrefix}${fmtMetricVal(r.paired_value, metric)}`;
        }
        row.append(left, right);
        ciList.append(row);
      }
    }
  }

  // 6) Lag-Aware Tag Signals for this experiment's target metric
  const sigCard = $("detail-signals-card");
  const sigBody = $("detail-signals-body");
  const sigTitle = $("detail-signals-title");
  const sigSub = $("detail-signals-sub");
  if (sigCard && sigBody) {
    sigBody.replaceChildren();
    const mkey = metric?.key || "";
    const sigs = (mkey && analytics?.tag_signals_by_metric?.[mkey]) || [];
    if (exp.kind === "tactic" || !sigs.length) {
      sigCard.hidden = true;
    } else {
      sigCard.hidden = false;
      if (sigTitle) sigTitle.textContent = `What Else Moves ${metric.label}`;
      if (sigSub) {
        sigSub.textContent =
          Number(metric.lag_days) >= 1
            ? `Tags from Daily Check-In paired with next morning's ${metric.label} (+1d lag).`
            : `Tags from Daily Check-In paired with same-day ${metric.label}.`;
      }
      for (const s of sigs.slice(0, 5)) {
        const r = document.createElement("div");
        r.className = "signal-row";
        const left = document.createElement("span");
        left.textContent = `${s.label} (${s.days_with}d with · ${s.days_without}d without)`;
        const right = document.createElement("strong");
        right.className = `num ${s.favorable ? "delta-pos" : "delta-neg"}`;
        right.textContent = s.delta_display;
        r.append(left, right);
        sigBody.append(r);
      }
    }
  }
}

// ── VIEW 2: FLAT HABITS LIST ─────────────────────────────────────────────────

export function renderHabitsView() {
  const listBox = $("habits-list");
  if (!listBox) return;
  listBox.replaceChildren();
  const analytics = state.dashboard?.analytics;
  const habits = (analytics?.experiments || []).filter((e) => e.status === "playbook");

  if (!habits.length) {
    const empty = document.createElement("section");
    empty.className = "card empty-starter-card stack-sm";
    const h = document.createElement("h2");
    h.textContent = "Your Habits";
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "Add a habit directly with an optional reminder, or graduate a winning experiment here.";
    const actionsRow = document.createElement("div");
    actionsRow.className = "toolbar-actions";
    const addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "btn btn-primary btn-sm";
    setBtnLabel(addBtn, "Add Habit", { icon: "plus" });
    addBtn.addEventListener("click", () => actions.openAddHabitDialog());
    const expBtn = document.createElement("button");
    expBtn.type = "button";
    expBtn.className = "btn btn-secondary btn-sm";
    const btnLabel = document.createElement("span");
    btnLabel.textContent = "View Experiments";
    expBtn.append(btnLabel, makeUiIcon("arrow-right"));
    expBtn.addEventListener("click", () => actions.switchView("experiments"));
    actionsRow.append(addBtn, expBtn);
    empty.append(h, p, actionsRow);
    listBox.append(empty);
    return;
  }

  const todayIso = localDateIso();
  const pendingCheckinByKey = buildPendingCheckinMap();

  for (const habit of habits) {
    const queuedToday = pendingCheckinByKey.get(`${habit.id}:${todayIso}`);
    const effectiveStatus =
      queuedToday !== undefined
        ? queuedToday === "clear"
          ? ""
          : queuedToday
        : habit.today_status;

    const linkedRem = (state.reminders || []).find((r) => r.target_id === habit.id) || null;

    const card = document.createElement("article");
    card.className = "card habit-card";

    const head = document.createElement("div");
    head.className = "exp-card-head";
    const title = document.createElement("h2");
    title.className = "exp-title";
    title.textContent = habit.title;
    const badges = document.createElement("div");
    badges.className = "exp-meta-row";
    const eb = document.createElement("span");
    eb.className = "badge";
    eb.textContent = effortDisplay(habit.effort || habit.lift);
    badges.append(eb);
    if ((habit.total_done || 0) > 0) {
      const db = document.createElement("span");
      db.className = "badge num";
      db.textContent = `${habit.total_done}d done`;
      badges.append(db);
    }
    head.append(title, badges);

    card.append(head);
    const cleanRule = String(habit.rule_text || "").trim();
    if (cleanRule && cleanRule.toLowerCase() !== String(habit.title || "").trim().toLowerCase()) {
      const rule = document.createElement("p");
      rule.className = "exp-rule";
      rule.textContent = cleanRule;
      card.append(rule);
    }

    if (habit.verdict_note) {
      const vn = document.createElement("div");
      vn.className = "tiny";
      vn.textContent = `Notes: ${habit.verdict_note}`;
      card.append(vn);
    }

    if (habit.impact?.label && habit.impact.status !== "gathering") {
      const imp = document.createElement("div");
      imp.className = "tiny muted num";
      imp.textContent = habit.impact.label;
      card.append(imp);
    }

    const rowActions = document.createElement("div");
    rowActions.className = "playbook-actions";

    const didBtn = document.createElement("button");
    didBtn.type = "button";
    didBtn.className =
      effectiveStatus === "done" ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";
    didBtn.setAttribute("aria-pressed", String(effectiveStatus === "done"));
    setBtnLabel(didBtn, "Did today", { icon: effectiveStatus === "done" ? "check" : "" });
    didBtn.addEventListener("click", () =>
      actions.toggleExperimentCheckin(habit.id, effectiveStatus === "done" ? "clear" : "done", {
        dateOverride: todayIso,
        loggedTime: habit.track_time ? habit.today_time || localTimeHHMM() : "",
      }),
    );
    rowActions.append(didBtn);

    if (habit.track_time && effectiveStatus === "done") {
      const timeWrap = document.createElement("label");
      timeWrap.className = "time-pill-wrap";
      const tLbl = document.createElement("span");
      tLbl.className = "muted tiny";
      tLbl.textContent = "at";
      const tInp = disableAutofill(document.createElement("input"));
      tInp.type = "time";
      tInp.className = "time-pill-input num";
      tInp.value = habit.today_time || localTimeHHMM();
      tInp.setAttribute("aria-label", `Time for ${habit.title}`);
      tInp.addEventListener("change", () => {
        actions.toggleExperimentCheckin(habit.id, "done", {
          dateOverride: todayIso,
          loggedTime: tInp.value,
        });
      });
      timeWrap.append(tLbl, tInp);
      rowActions.append(timeWrap);
    }

    const remBtn = document.createElement("button");
    remBtn.type = "button";
    if (linkedRem) {
      remBtn.className = linkedRem.enabled
        ? "btn btn-reminder-active btn-sm"
        : "btn btn-secondary btn-sm";
      const schedLbl = linkedRem.enabled
        ? formatReminderSchedule(linkedRem, { compact: true })
        : `${formatClock(linkedRem.time_hhmm)} (paused)`;
      setBtnLabel(remBtn, schedLbl, { icon: "bell" });
    } else {
      remBtn.className = "btn btn-secondary btn-sm";
      setBtnLabel(remBtn, "Remind", { icon: "bell" });
    }
    remBtn.addEventListener("click", () =>
      actions.openReminderDialog({
        targetType: "habit",
        targetId: habit.id,
        title: habit.title,
        body: habit.rule_text || "",
        url: "/#tab=habits",
        existingReminder: linkedRem,
      }),
    );
    rowActions.append(remBtn);

    const pauseBtn = document.createElement("button");
    pauseBtn.type = "button";
    pauseBtn.className = "btn btn-ghost btn-sm";
    setBtnLabel(pauseBtn, "Pause");
    pauseBtn.addEventListener("click", () =>
      quickUpdateExperiment(
        habit.id,
        { status: "shelved" },
        { toastMessage: `Paused "${habit.title}"` },
      ),
    );
    rowActions.append(pauseBtn);

    const retestBtn = document.createElement("button");
    retestBtn.type = "button";
    retestBtn.className = "btn btn-ghost btn-sm";
    setBtnLabel(retestBtn, "Re-test");
    retestBtn.addEventListener("click", () =>
      quickUpdateExperiment(
        habit.id,
        { status: "active", start_date: todayIso },
        {
          toastMessage: `Moved "${habit.title}" to Experiments for re-testing`,
          onSuccess: () => actions.openExperimentDetail(habit.id),
        },
      ),
    );
    rowActions.append(retestBtn);

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    setBtnLabel(editBtn, "Edit");
    editBtn.addEventListener("click", () => actions.openEditExperimentDialog(habit));
    rowActions.append(editBtn);

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger-ghost btn-sm";
    setBtnLabel(delBtn, "Delete");
    delBtn.addEventListener("click", async () => {
      const ok = await confirmAction({
        title: "Delete habit?",
        body: `Permanently delete "${habit.title}" and its check-ins?`,
        confirmLabel: "Delete",
        danger: true,
      });
      if (!ok) return;
      try {
        await apiJson(`/api/experiments/${encodeURIComponent(habit.id)}`, { method: "DELETE" });
        showToast(`Deleted "${habit.title}"`, { tone: "warm" });
        await actions.loadDashboard();
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });
    rowActions.append(delBtn);

    card.append(rowActions);
    listBox.append(card);
  }
}

export function wireExperimentsEvents() {
  const filterWrap = $("experiments-filter-chips");
  if (filterWrap) {
    for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
      filterWrap.querySelectorAll("[data-status]")
    )) {
      btn.addEventListener("click", () => {
        state.experimentsFilter = btn.dataset.status || "active";
        for (const other of /** @type {NodeListOf<HTMLElement>} */ (
          filterWrap.querySelectorAll("[data-status]")
        )) {
          other.setAttribute("aria-pressed", String(other === btn));
        }
        renderExperimentsView();
        scrollIntoViewSafe($("panel-experiments"), { block: "start" });
      });
    }
  }

  $("detail-sync-health-btn")?.addEventListener("click", () =>
    actions.syncHealthNow($("detail-sync-health-btn")),
  );

  $("detail-signals-ask-btn")?.addEventListener("click", () => {
    const exp = experimentById(state.activeExperimentId);
    const lbl = exp?.target_metric_label || "";
    actions.openAdvisorWithPrompt(buildTagSignalsPrompt(lbl));
  });
}
