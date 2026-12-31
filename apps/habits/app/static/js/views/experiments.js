import { disableAutofill, makeUiIcon, scrollIntoViewSafe } from "toolbox-ui";
import {
  renderContinuousChart,
  renderScaleTrendChart,
  renderScatterChart,
  renderSessionCompareChart,
} from "../../charts.js";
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

/**
 * Clean Variable -> Outcome visual formula pill using icons (zero raw arrow glyphs).
 */
function buildVarOutcomePill(exp) {
  const wrap = document.createElement("div");
  wrap.className = "var-outcome-pill";

  const vSpan = document.createElement("span");
  vSpan.className = "var-outcome-part";
  vSpan.textContent = exp.variable_summary || exp.title;

  const arrow = makeUiIcon("arrow-right", "ui-icon-sm");

  const tm = exp.target_metric_spec || metricByKey(exp.target_metric);
  const tLabel = exp.target_metric_label || tm?.label || "Outcome";
  const suffixBits = [];
  if (tm && Number(tm.lag_days) >= 1) suffixBits.push("+1d");
  if (tm?.source === "health") suffixBits.push("Health");
  if (exp.cadence === "session") suffixBits.push("Per-session");

  const oSpan = document.createElement("span");
  oSpan.className = "var-outcome-part is-outcome";
  oSpan.textContent = suffixBits.length ? `${tLabel} (${suffixBits.join(", ")})` : tLabel;

  wrap.append(vSpan, arrow, oSpan);
  return wrap;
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

  return box;
}

/**
 * Inline per-session (multiple×/day) 2-tap block logger:
 * Toggle With / Without, then tap Outcome rating (1-3) or enter numeric value.
 */
function buildSessionCaptureControl(exp) {
  const metric = exp.target_metric_spec || metricByKey(exp.target_metric) || {
    key: "focus",
    label: "Focus",
    type: "scale_1_3",
    options: { 1: "Low", 2: "Okay", 3: "High" },
  };
  const currentExp = state.sessionExposureDraft[exp.id] || "with";
  const todayCount = (exp.today_sessions || []).length;

  const wrap = document.createElement("div");
  wrap.className = "session-capture-box";

  const top = document.createElement("div");
  top.className = "session-capture-head";

  const expSeg = document.createElement("div");
  expSeg.className = "tb-segmented segmented-pills";
  expSeg.setAttribute("role", "group");
  expSeg.setAttribute("aria-label", `Block mode for ${exp.title}`);

  const withBtn = document.createElement("button");
  withBtn.type = "button";
  withBtn.setAttribute("aria-pressed", String(currentExp === "with"));
  setBtnLabel(withBtn, "With");

  const withoutBtn = document.createElement("button");
  withoutBtn.type = "button";
  withoutBtn.setAttribute("aria-pressed", String(currentExp === "without"));
  setBtnLabel(withoutBtn, "Without");

  const setExposure = (val) => {
    state.sessionExposureDraft[exp.id] = val;
    withBtn.setAttribute("aria-pressed", String(val === "with"));
    withoutBtn.setAttribute("aria-pressed", String(val === "without"));
  };
  withBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    setExposure("with");
  });
  withoutBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    setExposure("without");
  });
  expSeg.append(withBtn, withoutBtn);

  const tally = document.createElement("span");
  tally.className = "muted tiny num";
  tally.textContent =
    todayCount > 0
      ? `${todayCount} ${todayCount === 1 ? "block" : "blocks"} today`
      : `Tap ${metric.label} to log block`;
  top.append(expSeg, tally);
  wrap.append(top);

  if (metric.type === "scale_1_3") {
    const seg = document.createElement("div");
    seg.className = "seg-row";
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-label", `Log ${metric.label} for block`);
    for (const k of ["1", "2", "3"]) {
      const n = Number(k);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "seg-btn";
      btn.setAttribute("aria-pressed", "false");
      btn.textContent = metric.options?.[k] || k;
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        actions.logExperimentSession(exp.id, {
          exposure: state.sessionExposureDraft[exp.id] || "with",
          outcomeNum: n,
          metric,
        });
      });
      seg.append(btn);
    }
    wrap.append(seg);
  } else {
    const ctrl = document.createElement("div");
    ctrl.className = "number-metric-ctrl";
    const inp = disableAutofill(document.createElement("input"));
    inp.type = "number";
    inp.className = "num-metric-input num";
    inp.step = String(metric.step || 1);
    inp.placeholder = metric.unit ? `0 ${metric.unit}` : "Value";
    inp.setAttribute("aria-label", `${metric.label} value`);
    inp.addEventListener("click", (ev) => ev.stopPropagation());
    const logBtn = document.createElement("button");
    logBtn.type = "button";
    logBtn.className = "btn btn-primary btn-sm";
    setBtnLabel(logBtn, "Log block");
    logBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      actions.logExperimentSession(exp.id, {
        exposure: state.sessionExposureDraft[exp.id] || "with",
        outcomeNum: inp.value,
        metric,
      });
      inp.value = "";
    });
    ctrl.append(inp);
    if (metric.unit) {
      const u = document.createElement("span");
      u.className = "muted tiny";
      u.textContent = metric.unit;
      ctrl.append(u);
    }
    ctrl.append(logBtn);
    wrap.append(ctrl);
  }

  return wrap;
}

/**
 * Builds the inline target-metric quick-log control for Daily experiments.
 */
function buildInlineMetricControl(exp) {
  if (exp.cadence === "session") return null;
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
  lbl.textContent = `Outcome: ${metric.label}`;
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
  const vcfg = exp.variable_config || {};
  const isHealthVar = vcfg.source === "health";
  const isNumericVar = vcfg.source === "manual" && vcfg.type === "number";

  const queuedToday = pendingCheckinByKey.get(`${exp.id}:${todayIso}`);
  const effectiveStatus =
    queuedToday !== undefined
      ? queuedToday === "clear"
        ? ""
        : queuedToday
      : exp.today_status;
  const todayTime = exp.today_time || "";

  const checkRow = document.createElement("div");
  checkRow.className = "exp-check-row";

  const pair = document.createElement("div");
  pair.className = "exp-btn-pair";

  const renderManualButtons = () => {
    pair.replaceChildren();
    if (isNumericVar) {
      const inp = disableAutofill(document.createElement("input"));
      inp.type = "number";
      inp.className = "num-metric-input num";
      inp.step = String(vcfg.step || 1);
      inp.placeholder = vcfg.unit ? `0 ${vcfg.unit}` : "Value";
      inp.value = exp.today_variable_num != null ? String(exp.today_variable_num) : "";
      inp.setAttribute("aria-label", `${vcfg.label || exp.title} value`);
      inp.addEventListener("click", (ev) => ev.stopPropagation());

      const logBtn = document.createElement("button");
      logBtn.type = "button";
      logBtn.className = effectiveStatus === "done" ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";
      setBtnLabel(logBtn, effectiveStatus === "done" ? "Update" : "Log today", {
        icon: effectiveStatus === "done" ? "check" : "",
      });
      logBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (inp.value === "") {
          showToast("Enter a number first.", { tone: "warm" });
          return;
        }
        actions.toggleExperimentCheckin(exp.id, "done", {
          dateOverride: todayIso,
          variableNum: Number(inp.value),
        });
      });
      pair.append(inp);
      if (vcfg.unit) {
        const u = document.createElement("span");
        u.className = "muted tiny";
        u.textContent = vcfg.unit;
        pair.append(u);
      }
      pair.append(logBtn);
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

    if (isHealthVar && exp.today_manual_override) {
      const resetBtn = document.createElement("button");
      resetBtn.type = "button";
      resetBtn.className = "inline-link-btn";
      resetBtn.textContent = "Use Health";
      resetBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        actions.toggleExperimentCheckin(exp.id, "clear", { dateOverride: todayIso });
      });
      pair.append(resetBtn);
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
  };

  if (isHealthVar && !exp.today_manual_override) {
    const pill = document.createElement("span");
    const isMissed = effectiveStatus === "skipped";
    const isGood = effectiveStatus === "done" || effectiveStatus === "on_track";
    pill.className = isMissed
      ? "health-var-pill is-missed num"
      : isGood
        ? "health-var-pill is-ok num"
        : "health-var-pill num";
    const displayText = exp.today_display
      ? `From Health: ${exp.today_display}`
      : effectiveStatus === "done"
        ? "From Health: Done today"
        : effectiveStatus === "on_track"
          ? "From Health: On track"
          : "From Health: Waiting for today's log";
    pill.textContent = displayText;
    pair.append(pill);

    const refBtn = document.createElement("button");
    refBtn.type = "button";
    refBtn.className = "btn btn-ghost btn-sm";
    setBtnLabel(refBtn, "Refresh");
    refBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      actions.syncHealthNow(refBtn);
    });
    pair.append(refBtn);

    const ovBtn = document.createElement("button");
    ovBtn.type = "button";
    ovBtn.className = "inline-link-btn";
    ovBtn.textContent = "Override";
    ovBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      renderManualButtons();
    });
    pair.append(ovBtn);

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
  } else {
    renderManualButtons();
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
      const normSt = st === "on_track" ? "done" : st;
      const nextSt = nextDotCheckinStatus(normSt);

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
      dot.className = `day-dot ${normSt}`.trim();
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
  const isSession = exp.cadence === "session";
  const progWrap = document.createElement("div");
  progWrap.className = "exp-progress-wrap";
  const progHead = document.createElement("div");
  progHead.className = "exp-progress-head num";
  const progLeft = document.createElement("span");
  const targetDays = Math.max(1, Number(exp.target_days) || 7);
  const cycleDone = Number(exp.cycle_done) || 0;
  const cyclePartial = Number(exp.cycle_partial) || 0;
  const ss = exp.impact?.session_stats;
  if (isSession) {
    const tot = Number(ss?.total || exp.session_count || 0);
    progLeft.textContent = `${tot} ${tot === 1 ? "session" : "sessions"} (${ss?.with_n || 0} with · ${ss?.without_n || 0} without)`;
  } else {
    progLeft.textContent =
      cyclePartial > 0
        ? `${cycleDone}/${targetDays} done (${cyclePartial} partial)`
        : `${cycleDone}/${targetDays} done`;
  }

  const progRight = document.createElement("span");
  const rightBits = [];
  if (!isSession && (exp.current_streak || 0) > 0) rightBits.push(`${exp.current_streak}d streak`);
  if ((exp.days_remaining ?? 0) > 0) rightBits.push(`${exp.days_remaining}d left`);
  else rightBits.push("Trial window complete");
  progRight.textContent = rightBits.join(" · ");
  progHead.append(progLeft, progRight);

  const progBar = document.createElement("div");
  progBar.className = "tb-progress exp-progress";
  progBar.setAttribute("role", "progressbar");
  progBar.setAttribute("aria-valuemin", "0");
  const maxVal = isSession ? Math.max(6, targetDays) : targetDays;
  const curVal = isSession ? Math.min(Number(exp.session_count) || 0, maxVal) : Math.min(cycleDone, maxVal);
  progBar.setAttribute("aria-valuemax", String(maxVal));
  progBar.setAttribute("aria-valuenow", String(curVal));
  progBar.setAttribute("aria-label", `${exp.title} progress`);
  const progFill = document.createElement("span");
  progFill.className = "tb-progress-fill exp-progress-fill";
  progFill.style.setProperty("--progress", String(Math.max(0, Math.min(1, curVal / maxVal))));
  progBar.append(progFill);
  progWrap.append(progHead, progBar);
  return progWrap;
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

async function startHabitRetest(habit) {
  try {
    const res = await apiJson(`/api/experiments/${encodeURIComponent(habit.id)}/retest`, {
      method: "POST",
      body: JSON.stringify({ start_date: localDateIso() }),
    });
    const newExp = res?.experiment;
    showToast(
      res?.already_active
        ? `Opened active re-test for "${habit.title}"`
        : `Started re-test for "${habit.title}" (Habit kept intact)`,
      { tone: "ok" },
    );
    await actions.loadDashboard();
    if (newExp?.id) actions.openExperimentDetail(newExp.id, { returnTo: "habits" });
  } catch (err) {
    showToast(err.message || "Could not start re-test", { tone: "danger" });
  }
}

function renderQueuedReady() {
  const box = $("queued-ready-container");
  if (!box) return;
  box.replaceChildren();
  const ready = state.dashboard?.analytics?.queued_ready || [];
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
    b.className = "badge badge-accent";
    b.textContent = "Queued trial ready";
    titleRow.append(h, b);
    head.append(titleRow);

    const foot = document.createElement("div");
    foot.className = "rotate-ready-foot";
    const p = document.createElement("p");
    p.className = "exp-rule";
    p.textContent = exp.waiting_on_title
      ? `"${exp.waiting_on_title}" is no longer blocking ${exp.target_metric_label}. Ready to start.`
      : `Ready to start testing on ${exp.target_metric_label}.`;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-primary btn-sm";
    setBtnLabel(btn, `Start now (${exp.target_days || 7}d)`);
    btn.addEventListener("click", async () => {
      await quickUpdateExperiment(
        exp.id,
        { status: "active", start_date: localDateIso(), waiting_on_experiment_id: "" },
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
  h.textContent = "Design your first experiment";
  const p = document.createElement("p");
  p.className = "muted tiny";
  p.textContent = "Pair any Health or manual input with an outcome metric and real graph.";

  const row = document.createElement("div");
  row.className = "chip-row";
  const starters = [
    ["sleep", "Better sleep"],
    ["focus", "Focus blocks"],
    ["energy", "Afternoon energy"],
    ["timing", "Supplement / med timing"],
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

// ── VIEW 1: EXPERIMENTS LIST (with Inline Capture & Zero Confounding Spam) ───

export function renderExperimentsView() {
  renderQueuedReady();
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
      const labelMap = { queued: "Queued", shelved: "Paused", archived: "Archived" };
      p.textContent = `No ${labelMap[state.experimentsFilter]?.toLowerCase() || ""} experiments yet.`;
      card.append(p);
      grid.append(card);
    }
    return;
  }

  const todayIso = localDateIso();
  const pendingCheckinByKey = buildPendingCheckinMap();
  const renderedMetricKeys = new Set();

  for (const exp of filtered) {
    if (exp.status === "active") {
      const isSession = exp.cadence === "session";
      const queuedToday = pendingCheckinByKey.get(`${exp.id}:${todayIso}`);
      const effectiveStatus =
        queuedToday !== undefined
          ? queuedToday === "clear"
            ? ""
            : queuedToday
          : exp.today_status;
      const needsCheckin = isSession
        ? (exp.today_sessions || []).length === 0
        : !effectiveStatus;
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
      } else if (needsCheckin && !isSession && exp.variable_config?.source !== "health") {
        const bChk = document.createElement("span");
        bChk.className = "badge badge-warn";
        bChk.textContent = "Check in today";
        titleRow.append(bChk);
      }

      const meta = document.createElement("div");
      meta.className = "exp-meta-row";

      const dayB = document.createElement("span");
      dayB.className = "badge badge-accent num";
      dayB.textContent = `Day ${exp.elapsed_days}/${exp.target_days}`;
      meta.append(dayB);

      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "btn btn-ghost btn-sm exp-card-open-btn";
      const openLbl = document.createElement("span");
      openLbl.textContent = "Graph";
      openBtn.append(openLbl, makeUiIcon("arrow-right", "ui-icon-sm"));
      openBtn.addEventListener("click", () => actions.openExperimentDetail(exp.id));
      meta.append(openBtn);

      head.append(titleRow, meta);

      const rule = document.createElement("p");
      rule.className = "exp-rule";
      rule.textContent = exp.rule_text;

      card.append(head, buildVarOutcomePill(exp), rule, buildProgressBar(exp));

      if (isSession) {
        card.append(buildSessionCaptureControl(exp));
        if (exp.ready_for_verdict) {
          const revRow = document.createElement("div");
          revRow.className = "exp-btn-pair";
          const revBtn = document.createElement("button");
          revBtn.type = "button";
          revBtn.className = "btn btn-warm btn-sm";
          setBtnLabel(revBtn, "Review");
          revBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            actions.openVerdictDialog(exp);
          });
          revRow.append(revBtn);
          card.append(revRow);
        }
      } else {
        card.append(buildCheckinControls(exp, { includeDots: false }));
        if (exp.target_metric && !renderedMetricKeys.has(exp.target_metric)) {
          const mCtrl = buildInlineMetricControl(exp);
          if (mCtrl) {
            renderedMetricKeys.add(exp.target_metric);
            card.append(mCtrl);
          }
        }
      }

      const signalStrip = buildSignalStrip(exp);
      if (signalStrip) card.append(signalStrip);

      grid.append(card);
    } else {
      // Queued / Paused / Archived experiment card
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
      badges.append(sb);
      head.append(titleBtn, badges);

      const rule = document.createElement("p");
      rule.className = "muted tiny";
      rule.textContent = exp.rule_text;
      card.append(head, buildVarOutcomePill(exp), rule);

      if (exp.status === "queued") {
        const waitRow = document.createElement("div");
        waitRow.className = "tiny muted";
        if (exp.waiting_on_title && !exp.queue_ready) {
          waitRow.textContent = `Queued behind "${exp.waiting_on_title}" (same outcome: ${exp.target_metric_label}).`;
        } else {
          waitRow.textContent = `Ready to start testing on ${exp.target_metric_label}.`;
        }
        card.append(waitRow);
      } else if (exp.verdict_note) {
        const vn = document.createElement("div");
        vn.className = "tiny";
        vn.textContent = `Takeaway: ${exp.verdict_note}`;
        card.append(vn);
      }

      const rowActions = document.createElement("div");
      rowActions.className = "playbook-actions";

      const reBtn = document.createElement("button");
      reBtn.type = "button";
      reBtn.className = exp.queue_ready ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";
      setBtnLabel(
        reBtn,
        exp.status === "queued"
          ? `Start now (${exp.target_days || 7}d)`
          : `Run again (${exp.target_days || 7}d)`,
      );
      reBtn.addEventListener("click", () =>
        quickUpdateExperiment(
          exp.id,
          { status: "active", start_date: localDateIso(), waiting_on_experiment_id: "" },
          {
            toastMessage: `Started "${exp.title}"`,
            onSuccess: () => actions.openExperimentDetail(exp.id),
          },
        ),
      );
      rowActions.append(reBtn);

      if (exp.status !== "queued") {
        const keepBtn = document.createElement("button");
        keepBtn.type = "button";
        keepBtn.className = "btn btn-ghost btn-sm";
        setBtnLabel(keepBtn, "Move to Habits");
        keepBtn.addEventListener("click", () =>
          quickUpdateExperiment(exp.id, { status: "playbook" }, { toastMessage: `Moved "${exp.title}" to Habits` }),
        );
        rowActions.append(keepBtn);
      }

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
          body: `Permanently delete "${exp.title}" and its logs?`,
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

function renderComparisonStrip(exp, metric) {
  const box = $("detail-chart-comparison");
  if (!box) return;
  box.replaceChildren();
  const imp = exp.impact || {};
  const isSession = exp.cadence === "session";
  const hasOnOff = imp.on_avg != null && imp.off_avg != null;
  const hasSplit = Boolean(imp.timing_insight?.summary);

  if (!hasOnOff && !hasSplit) {
    box.hidden = true;
    return;
  }
  box.hidden = false;

  if (hasSplit && imp.chart_mode === "scatter") {
    const sp = imp.timing_insight;
    const items = [
      [sp.is_time ? `Before ${sp.cutoff_label}` : `Below ${sp.cutoff_label}`, `${fmtMetricVal(sp.low_avg, metric)} (${sp.low_n}d)`],
      [sp.is_time ? `After ${sp.cutoff_label}` : `${sp.cutoff_label}+`, `${fmtMetricVal(sp.high_avg, metric)} (${sp.high_n}d)`],
    ];
    if (imp.pearson_r != null) {
      items.push(["Correlation", `r = ${imp.pearson_r >= 0 ? "+" : ""}${imp.pearson_r.toFixed(2)}`]);
    }
    for (const [k, v] of items) {
      const cell = document.createElement("div");
      cell.className = "comparison-cell";
      const kl = document.createElement("span");
      kl.className = "muted tiny";
      kl.textContent = k;
      const vl = document.createElement("strong");
      vl.className = "num";
      vl.textContent = v;
      cell.append(kl, vl);
      box.append(cell);
    }
    return;
  }

  if (hasOnOff) {
    const items = [
      [isSession ? `With (${imp.on_days})` : `Trial days (${imp.on_days})`, fmtMetricVal(imp.on_avg, metric)],
      [isSession ? `Without (${imp.off_days})` : `${imp.baseline_label} (${imp.off_days})`, fmtMetricVal(imp.off_avg, metric)],
      [
        "Difference",
        imp.delta != null
          ? `${imp.delta > 0 ? "+" : ""}${metric?.type === "scale_1_3" ? imp.delta.toFixed(2) : imp.delta.toFixed(1)}${metric?.unit ? ` ${metric.unit}` : ""}`
          : "—",
      ],
    ];
    for (const [k, v] of items) {
      const cell = document.createElement("div");
      cell.className = "comparison-cell";
      const kl = document.createElement("span");
      kl.className = "muted tiny";
      kl.textContent = k;
      const vl = document.createElement("strong");
      vl.className = "num";
      vl.textContent = v;
      cell.append(kl, vl);
      box.append(cell);
    }
  }
}

export function renderDetailView() {
  const exp = experimentById(state.activeExperimentId);
  if (!exp) return;

  const backLbl = $("detail-back-label");
  if (backLbl) {
    backLbl.textContent = state.detailReturnView === "habits" ? "Habits" : "All Experiments";
  }

  const analytics = state.dashboard?.analytics;
  const linkedRem = (state.reminders || []).find((r) => r.target_id === exp.id) || null;
  const metric = exp.target_metric_spec || metricByKey(exp.target_metric);
  const isSession = exp.cadence === "session";
  const chartMode = exp.impact?.chart_mode || (isSession ? "session_compare" : "timeseries");

  // 1) Header actions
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
        targetType: exp.status === "playbook" ? "habit" : "experiment",
        targetId: exp.id,
        title: exp.title,
        body: exp.rule_text || "",
        url: exp.status === "playbook" ? "/#tab=habits" : `/#tab=experiments&exp=${exp.id}`,
        existingReminder: linkedRem,
      }),
    );
    actsBox.append(remBtn);

    if (exp.status === "playbook") {
      const retestBtn = document.createElement("button");
      retestBtn.type = "button";
      retestBtn.className = "btn btn-secondary btn-sm";
      setBtnLabel(retestBtn, exp.active_retest_id ? "View re-test" : "Re-test");
      retestBtn.addEventListener("click", () => {
        if (exp.active_retest_id) actions.openExperimentDetail(exp.active_retest_id, { returnTo: "habits" });
        else startHabitRetest(exp);
      });
      actsBox.append(retestBtn);
    } else {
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
    }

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
        title: exp.status === "playbook" ? "Delete habit?" : "Delete experiment?",
        body: `Permanently delete "${exp.title}" and its logs?`,
        confirmLabel: "Delete",
        danger: true,
      });
      if (!ok) return;
      try {
        await apiJson(`/api/experiments/${encodeURIComponent(exp.id)}`, { method: "DELETE" });
        showToast(`Deleted "${exp.title}"`, { tone: "warm" });
        actions.switchView(state.detailReturnView === "habits" ? "habits" : "experiments");
        await actions.loadDashboard();
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });
    actsBox.append(delBtn);
  }

  // 2) Summary Card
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
    meta.append(stB);
    const effB = document.createElement("span");
    effB.className = "badge";
    effB.textContent = effortDisplay(exp.effort || exp.lift);
    meta.append(effB);
    head.append(titleRow, meta);

    const rule = document.createElement("p");
    rule.className = "exp-rule";
    rule.textContent = exp.rule_text;

    sumCard.append(head, buildVarOutcomePill(exp), rule);
    if (exp.why_it_helps) {
      const why = document.createElement("p");
      why.className = "muted tiny";
      why.textContent = exp.why_it_helps;
      sumCard.append(why);
    }

    if (exp.status !== "playbook") {
      sumCard.append(buildProgressBar(exp));
    }
    if (exp.status === "active") {
      if (isSession) {
        sumCard.append(buildSessionCaptureControl(exp));
      } else {
        sumCard.append(buildCheckinControls(exp, { includeDots: true, includeReviewBtn: false }));
        const mCtrl = buildInlineMetricControl(exp);
        if (mCtrl) sumCard.append(mCtrl);
      }
    }

    const sig = buildSignalStrip(exp);
    if (sig) sumCard.append(sig);
  }

  // 3) Single Quiet Same-Outcome Confounding Note (ONLY right above chart, with Pause <other>)
  const cfBox = $("detail-confounding-banner");
  if (cfBox) {
    cfBox.replaceChildren();
    const overlaps = exp.overlaps || [];
    if (!overlaps.length) {
      cfBox.hidden = true;
    } else {
      cfBox.hidden = false;
      const topRow = document.createElement("div");
      topRow.className = "confound-top-row";
      const copy = document.createElement("span");
      copy.className = "tiny";
      copy.textContent = exp.confounding_note || "Another active trial targets the same outcome.";
      topRow.append(copy);
      cfBox.append(topRow);

      const actRow = document.createElement("div");
      actRow.className = "chip-row compact-chips";
      for (const ov of overlaps) {
        const viewBtn = document.createElement("button");
        viewBtn.type = "button";
        viewBtn.className = "chip-btn chip-btn-xs";
        viewBtn.textContent = ov.shared_days > 0 ? `${ov.title} (${ov.shared_days}d)` : ov.title;
        viewBtn.addEventListener("click", () => actions.openExperimentDetail(ov.id));
        actRow.append(viewBtn);

        if (ov.status === "active") {
          const pauseBtn = document.createElement("button");
          pauseBtn.type = "button";
          pauseBtn.className = "btn btn-secondary btn-sm";
          setBtnLabel(pauseBtn, `Pause "${ov.title.slice(0, 22)}"`);
          pauseBtn.addEventListener("click", () =>
            quickUpdateExperiment(
              ov.id,
              { status: "shelved" },
              { toastMessage: `Paused "${ov.title}" to isolate this trial` },
            ),
          );
          actRow.append(pauseBtn);
        }
      }
      cfBox.append(actRow);
    }
  }

  // 4) Adaptive Chart Card (Scatter / Time-series / With-vs-Without + Timeline)
  const chartCard = $("detail-chart-card");
  const chartWrap = $("detail-chart-wrap");
  const chartTitle = $("detail-chart-title");
  const chartSub = $("detail-chart-sub");
  const modeBar = $("detail-chart-mode-bar");
  const modePrimBtn = $("detail-chart-mode-primary");
  const modeSecBtn = $("detail-chart-mode-secondary");
  const modePrimLbl = $("detail-chart-mode-primary-lbl");
  const modeSecLbl = $("detail-chart-mode-secondary-lbl");
  const syncBtn = $("detail-sync-health-btn");
  const tfWrap = $("detail-timeframe-wrap");

  if (chartCard && chartWrap) {
    const allSeries = analytics?.metric_series || [];
    const targetSeries =
      (metric && allSeries.find((ms) => ms.key === metric.key)) || allSeries[0] || null;
    chartCard.hidden = false;
    renderComparisonStrip(exp, metric);

    const hasToggle = chartMode === "scatter" || chartMode === "session_compare";
    if (modeBar) modeBar.hidden = !hasToggle;
    if (hasToggle && modePrimLbl && modeSecLbl && modePrimBtn && modeSecBtn) {
      if (chartMode === "scatter") {
        modePrimLbl.textContent = "Scatter";
        modeSecLbl.textContent = "Over time";
      } else {
        modePrimLbl.textContent = "With vs Without";
        modeSecLbl.textContent = "Timeline";
      }
      modePrimBtn.setAttribute("aria-pressed", String(state.detailChartView !== "secondary"));
      modeSecBtn.setAttribute("aria-pressed", String(state.detailChartView === "secondary"));
    }

    const usesHealth =
      exp.variable_config?.source === "health" || targetSeries?.source === "health";
    if (syncBtn) syncBtn.hidden = !(state.healthBridgeConfigured && usesHealth);
    if (tfWrap) tfWrap.hidden = isSession;

    if (chartMode === "session_compare") {
      if (chartTitle) {
        chartTitle.textContent = `${exp.variable_config?.label || exp.title} vs ${metric?.label || "Outcome"}`;
      }
      if (chartSub) {
        chartSub.textContent =
          state.detailChartView === "secondary"
            ? "Chronological session blocks colored by With vs Without."
            : "Side-by-side comparison of blocks With vs Without this variable.";
      }
      renderSessionCompareChart(chartWrap, exp, metric, {
        mode: state.detailChartView === "secondary" ? "timeline" : "compare",
      });
    } else if (chartMode === "scatter" && state.detailChartView !== "secondary") {
      if (chartTitle) {
        chartTitle.textContent = `${exp.variable_config?.label || "Input"} vs ${metric?.label || "Outcome"}`;
      }
      if (chartSub) {
        const bits = [];
        if (Number(metric?.lag_days) >= 1) bits.push("Next-morning outcome (+1d)");
        if (usesHealth) bits.push("Synced from Health");
        chartSub.textContent = bits.join(" · ") || "Each dot pairs a logged input with its outcome.";
      }
      renderScatterChart(chartWrap, exp, metric);
    } else if (targetSeries) {
      if (chartTitle) {
        chartTitle.textContent = targetSeries.unit
          ? `${targetSeries.label} (${targetSeries.unit})`
          : `${targetSeries.label} Trend`;
      }
      if (chartSub) {
        const bits = [];
        if (Number(targetSeries.lag_days) >= 1) bits.push("Next-morning (+1d lag)");
        if (usesHealth) bits.push("Synced from Health");
        if ((exp.overlap_dates || []).length) bits.push("Amber dots mark same-outcome overlap dates");
        chartSub.textContent = bits.join(" · ") || "Shaded days mark active days for this trial.";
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
    } else {
      chartCard.hidden = true;
    }
  }

  // 5) Recent Sessions OR Check-Ins & Paired Outcomes (zero redundant per-row overlap badges)
  const ciHeading = $("detail-checkins-heading");
  const ciList = $("detail-checkins-list");
  const ciMeta = $("detail-checkins-meta");
  if (ciList) {
    ciList.replaceChildren();
    if (isSession) {
      if (ciHeading) ciHeading.textContent = "Recent Sessions";
      const sessRows = [...(exp.impact?.session_stats?.sessions || [])].reverse().slice(0, 24);
      if (ciMeta) ciMeta.textContent = sessRows.length ? `${sessRows.length} logged` : "";
      if (!sessRows.length) {
        const p = document.createElement("p");
        p.className = "muted small-note";
        p.textContent = "No sessions yet. Pick With or Without above and tap a rating.";
        ciList.append(p);
      } else {
        for (const s of sessRows) {
          const row = document.createElement("div");
          row.className = "checkin-log-row";

          const left = document.createElement("div");
          left.className = "exp-meta-row";
          const dt = document.createElement("strong");
          dt.className = "tiny num";
          dt.textContent = `${prettyShortDate(s.date)}${s.time_label ? ` · ${formatClock(s.time_label)}` : ""}`;
          const b = document.createElement("span");
          b.className = s.exposure === "without" ? "badge" : "badge badge-accent";
          b.textContent = s.exposure === "without" ? "Without" : "With";
          left.append(dt, b);

          const right = document.createElement("div");
          right.className = "exp-meta-row";
          const valEl = document.createElement("strong");
          valEl.className = "tiny num";
          valEl.textContent =
            metric?.type === "scale_1_3"
              ? `${metric.label}: ${metric.options?.[String(Math.round(s.outcome_num))] || s.outcome_num}`
              : fmtMetricVal(s.outcome_num, metric);
          const delBtn = document.createElement("button");
          delBtn.type = "button";
          delBtn.className = "btn-icon";
          delBtn.setAttribute("aria-label", "Remove session");
          delBtn.append(makeUiIcon("close", "ui-icon-sm"));
          delBtn.addEventListener("click", () => actions.deleteExperimentSession(exp.id, s.id));
          right.append(valEl, delBtn);

          row.append(left, right);
          ciList.append(row);
        }
      }
    } else {
      if (ciHeading) ciHeading.textContent = "Recent Check-Ins";
      const rows = exp.recent_checkins || [];
      if (ciMeta) ciMeta.textContent = rows.length ? `${rows.length} logged` : "";
      if (!rows.length) {
        const p = document.createElement("p");
        p.className = "muted small-note";
        p.textContent = "No check-ins yet.";
        ciList.append(p);
      } else {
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
            r.status === "done" || r.status === "on_track"
              ? "badge badge-ok"
              : r.status === "partial"
                ? "badge badge-accent"
                : "badge";
          stBadge.textContent =
            r.display ||
            (r.status === "done"
              ? "Done"
              : r.status === "on_track"
                ? "On track"
                : r.status === "partial"
                  ? "Partial"
                  : "Skipped");
          left.append(stBadge);

          if (r.source === "health") {
            const hb = document.createElement("span");
            hb.className = "muted tiny";
            hb.textContent = "Health";
            left.append(hb);
          } else if (r.logged_time) {
            const tm = document.createElement("span");
            tm.className = "muted tiny num";
            tm.textContent = formatClock(r.logged_time);
            left.append(tm);
          } else if (r.variable_num != null) {
            const vn = document.createElement("span");
            vn.className = "muted tiny num";
            const u = exp.variable_config?.unit ? ` ${exp.variable_config.unit}` : "";
            vn.textContent = `${r.variable_num}${u}`;
            left.append(vn);
          }

          const right = document.createElement("span");
          right.className = "muted tiny num";
          if (metric && r.paired_value != null) {
            const lagPrefix = Number(metric.lag_days) >= 1 ? "Next AM: " : "";
            right.textContent = `${lagPrefix}${fmtMetricVal(r.paired_value, metric)}`;
          }
          row.append(left, right);
          ciList.append(row);
        }
      }
    }
  }

  // 6) Lag-Aware Tag Signals card (preserved for daily trials)
  const sigCard = $("detail-signals-card");
  const sigBody = $("detail-signals-body");
  const sigTitle = $("detail-signals-title");
  const sigSub = $("detail-signals-sub");
  if (sigCard && sigBody) {
    sigBody.replaceChildren();
    const mkey = metric?.key || "";
    const sigs = (mkey && analytics?.tag_signals_by_metric?.[mkey]) || [];
    if (!sigs.length) {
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

// ── VIEW 2: HABITS LIST (Visibly Linked to Proven Experiments + Standalone Habits) ──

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
    p.textContent = "Add a habit directly with +, or graduate a winning experiment here.";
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

    // Clickable trial evidence link for graduated experiments
    if (habit.has_trial_evidence && habit.evidence_badge) {
      const evRow = document.createElement("div");
      evRow.className = "habit-evidence-row";
      const evBtn = document.createElement("button");
      evBtn.type = "button";
      evBtn.className = "habit-evidence-pill num";
      const txt = document.createElement("span");
      txt.textContent = `Proven: ${habit.evidence_badge}`;
      evBtn.append(txt, makeUiIcon("arrow-right", "ui-icon-sm"));
      evBtn.addEventListener("click", () =>
        actions.openExperimentDetail(habit.id, { returnTo: "habits" }),
      );
      evRow.append(evBtn);
      card.append(evRow);
    }

    const cleanRule = String(habit.rule_text || "").trim();
    if (cleanRule && cleanRule.toLowerCase() !== String(habit.title || "").trim().toLowerCase()) {
      const rule = document.createElement("p");
      rule.className = "exp-rule";
      rule.textContent = cleanRule;
      card.append(rule);
    }

    if (habit.verdict_note) {
      const vn = document.createElement("div");
      vn.className = "tiny muted";
      vn.textContent = `Takeaway: ${habit.verdict_note}`;
      card.append(vn);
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

    const retestBtn = document.createElement("button");
    retestBtn.type = "button";
    retestBtn.className = habit.active_retest_id ? "btn btn-secondary btn-sm" : "btn btn-ghost btn-sm";
    setBtnLabel(
      retestBtn,
      habit.active_retest_id ? "View re-test" : habit.has_trial_evidence ? "Re-test" : "Test impact",
    );
    retestBtn.addEventListener("click", () => {
      if (habit.active_retest_id) {
        actions.openExperimentDetail(habit.active_retest_id, { returnTo: "habits" });
      } else {
        startHabitRetest(habit);
      }
    });
    rowActions.append(retestBtn);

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
        body: `Permanently delete "${habit.title}" and its logs?`,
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

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#detail-chart-mode-bar [data-chart-view]")
  )) {
    btn.addEventListener("click", () => {
      state.detailChartView = btn.dataset.chartView || "primary";
      renderDetailView();
    });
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
