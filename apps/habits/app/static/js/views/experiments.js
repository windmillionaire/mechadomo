import { disableAutofill, makeUiIcon, printSection, scrollIntoViewSafe, tbIcon } from "toolbox-ui";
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
  shiftDate,
  weekdayLetter,
} from "../format.js";
import { buildPendingCheckinMap, buildPendingSessionCountMap } from "../offline.js";
import { actions, experimentById, metricByKey, state, tagLabelFor } from "../state.js";

function nextDotCheckinStatus(curStatus) {
  if (!curStatus) return "done";
  if (curStatus === "done") return "partial";
  if (curStatus === "partial") return "skipped";
  return "clear";
}

function shortWeekdayLabel(iso) {
  const d = new Date(`${iso}T12:00:00`);
  return d.toLocaleDateString(undefined, { weekday: "short" });
}

function fmtSignedShift(delta, metric) {
  if (delta == null || Number.isNaN(Number(delta))) return "—";
  const n = Number(delta);
  const sign = n >= 0 ? "+" : "";
  if (metric?.type === "scale_1_3") return `${sign}${n.toFixed(2)}`;
  const unit = String(metric?.unit || "").trim();
  const sep = !unit || unit.startsWith("/") ? "" : " ";
  const dec = unit === "hrs" ? 2 : 1;
  return `${sign}${n.toFixed(dec)}${sep}${unit}`;
}

function fmtIqrRange(q1, q3, metric) {
  if (q1 == null || q3 == null) return "";
  const unit = String(metric?.unit || "").trim();
  const sep = !unit || unit.startsWith("/") ? "" : " ";
  if (metric?.type === "scale_1_3") {
    return `IQR ${Number(q1).toFixed(2)}–${Number(q3).toFixed(2)}`;
  }
  return `IQR ${Number(q1).toFixed(1)}–${Number(q3).toFixed(1)}${sep}${unit}`;
}

function makeDotCircle(status, isHealth) {
  const circle = document.createElement("span");
  circle.className = `dot-circle ${status || ""} ${isHealth ? "health" : ""}`.trim();
  circle.setAttribute("aria-hidden", "true");
  if (status === "done" && isHealth) {
    circle.textContent = "H";
  } else if (status === "done") {
    circle.append(tbIcon("check", "sm"));
  }
  return circle;
}

function rhythmBadgeSpec(habit) {
  const pct = Number(habit.rolling_consistency_21d ?? 0);
  const days = Number(habit.consistency_21d_days ?? 0);
  if (days < 3 && (habit.total_done || 0) === 0) {
    return { cls: "badge", text: "New habit" };
  }
  if (habit.quiet_drift) {
    return { cls: "badge badge-warn num", text: `${pct}% · quiet lately` };
  }
  if (pct >= 75) {
    return { cls: "badge badge-ok num", text: `${pct}% steady (21d)` };
  }
  if (pct < 45 && days >= 7) {
    return { cls: "badge badge-warn num", text: `${pct}% (21d)` };
  }
  return { cls: "badge num", text: `${pct}% rhythm (21d)` };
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

function buildCardFormulaLine(exp) {
  const wrap = document.createElement("span");
  wrap.className = "exp-card-formula";

  const vSpan = document.createElement("span");
  vSpan.textContent = exp.variable_summary || exp.title;

  const arrow = makeUiIcon("arrow-right", "ui-icon-sm");

  const tm = exp.target_metric_spec || metricByKey(exp.target_metric);
  const tLabel = exp.target_metric_label || tm?.label || "Outcome";
  const suffixBits = [];
  if (tm && Number(tm.lag_days) >= 1) suffixBits.push("+1d");
  if (exp.cadence === "session") suffixBits.push("Per-session");

  const oSpan = document.createElement("span");
  oSpan.className = "is-outcome";
  oSpan.textContent = suffixBits.length ? `${tLabel} (${suffixBits.join(", ")})` : tLabel;

  wrap.append(vSpan, arrow, oSpan);
  return wrap;
}

function buildUnifiedHealthStrip(exp, metric, { includeOutcomeReading = true } = {}) {
  const todayIso = localDateIso();
  const pendingCheckinByKey = buildPendingCheckinMap();
  const queuedToday = pendingCheckinByKey.get(`${exp.id}:${todayIso}`);
  const effectiveStatus =
    queuedToday !== undefined
      ? queuedToday === "clear"
        ? ""
        : queuedToday
      : exp.today_status;

  const box = document.createElement("div");
  box.className = "health-sync-pair";

  const cells = document.createElement("div");
  cells.className = "health-sync-cells";

  const varCell = document.createElement("div");
  varCell.className = "health-sync-cell";
  const varK = document.createElement("span");
  varK.className = "health-sync-k";
  varK.textContent = exp.today_display ? "Today (Health)" : "Logged (Health)";
  const varV = document.createElement("strong");
  const isMissed = effectiveStatus === "skipped";
  const isGood = effectiveStatus === "done" || effectiveStatus === "on_track";
  varV.className = isMissed
    ? "health-sync-v is-missed num"
    : isGood
      ? "health-sync-v is-ok num"
      : "health-sync-v num";
  varV.textContent = exp.today_display
    ? exp.today_display
    : effectiveStatus === "done"
      ? "Done today"
      : effectiveStatus === "on_track"
        ? "On track"
        : "Waiting for log";
  varCell.append(varK, varV);
  cells.append(varCell);

  const reading = metric ? todayMetricReadingFor(metric) : null;
  if (includeOutcomeReading && metric) {
    const outCell = document.createElement("div");
    outCell.className = "health-sync-cell";
    const outK = document.createElement("span");
    outK.className = "health-sync-k";
    outK.textContent =
      Number(metric.lag_days) >= 1 ? `Next AM ${metric.label}` : metric.label;
    const outV = document.createElement("strong");
    outV.className = "health-sync-v num";
    outV.textContent = reading ? fmtMetricVal(reading.value, metric) : "—";
    outCell.append(outK, outV);
    cells.append(outCell);
  } else if (reading && metric) {
    const outCell = document.createElement("div");
    outCell.className = "health-sync-cell";
    const outK = document.createElement("span");
    outK.className = "health-sync-k";
    outK.textContent =
      Number(metric.lag_days) >= 1 ? `Next AM ${metric.label}` : metric.label;
    const outV = document.createElement("strong");
    outV.className = "health-sync-v num";
    outV.textContent = fmtMetricVal(reading.value, metric);
    outCell.append(outK, outV);
    cells.append(outCell);
  }

  const refBtn = document.createElement("button");
  refBtn.type = "button";
  refBtn.className = "btn-icon health-sync-refresh-btn";
  refBtn.setAttribute("aria-label", `Refresh Health data for ${exp.title}`);
  refBtn.title = "Refresh Health data";
  refBtn.append(tbIcon("retry", "sm"));
  refBtn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    actions.syncHealthNow(refBtn);
  });

  box.append(cells, refBtn);
  return box;
}

function buildSignalStrip(exp, { reviewAction = null } = {}) {
  const imp = exp.impact;
  if (!imp || !imp.label) return null;

  const box = document.createElement("div");
  box.className = `exp-signal-strip is-${imp.status || "gathering"}${reviewAction ? " has-action" : ""}`;

  const copy = document.createElement("div");
  copy.className = "exp-signal-copy";

  const top = document.createElement("div");
  top.className = "exp-signal-top";
  const lbl = document.createElement("strong");
  lbl.className = "exp-signal-label num";
  lbl.textContent = imp.label;
  top.append(lbl);
  copy.append(top);

  if (imp.detail) {
    const det = document.createElement("div");
    det.className = "muted tiny num";
    det.textContent = imp.detail;
    copy.append(det);
  }

  box.append(copy);

  if (typeof reviewAction === "function") {
    const revBtn = document.createElement("button");
    revBtn.type = "button";
    revBtn.className = "btn btn-warm btn-sm exp-signal-action";
    setBtnLabel(revBtn, "Review");
    revBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      reviewAction();
    });
    box.append(revBtn);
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
  const todayIso = localDateIso();
  const queuedTodayCount = buildPendingSessionCountMap().get(`${exp.id}:${todayIso}`) || 0;
  const todayCount = (exp.today_sessions || []).length + queuedTodayCount;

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
  const queuedSuffix = queuedTodayCount > 0 ? ` (${queuedTodayCount} queued)` : "";
  tally.textContent =
    todayCount > 0
      ? `${todayCount} ${todayCount === 1 ? "block" : "blocks"} today${queuedSuffix}`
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
    const needsHonestInspector = Boolean(exp.track_time || isNumericVar || vcfg.type === "health_time" || vcfg.type === "health_number");
    for (const d of exp.recent_dates || []) {
      const qDot = pendingCheckinByKey.get(`${exp.id}:${d.date}`);
      const st = qDot !== undefined ? (qDot === "clear" ? "" : qDot) : d.status || "";
      const normSt = st === "on_track" ? "done" : st;
      const isHealthDot = qDot === undefined && d.source === "health" && normSt === "done";
      const nextSt = nextDotCheckinStatus(normSt);

      const dotBtn = document.createElement("button");
      dotBtn.type = "button";
      dotBtn.className = `day-dot-btn${d.date === todayIso ? " is-selected" : ""}`;
      const statusText = st || "unlogged";
      const nextText = nextSt === "clear" ? "clear" : nextSt;
      dotBtn.title =
        needsHonestInspector && d.date !== todayIso
          ? `${prettyShortDate(d.date)}: ${statusText} (click to inspect & backfill)`
          : `${prettyShortDate(d.date)}: ${statusText} (click to set ${nextText})`;
      dotBtn.setAttribute(
        "aria-label",
        needsHonestInspector && d.date !== todayIso
          ? `${prettyShortDate(d.date)}: ${statusText}. Activate to inspect day.`
          : `${prettyShortDate(d.date)}: ${statusText}. Activate to mark ${nextText}.`,
      );
      dotBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (needsHonestInspector && d.date !== todayIso) {
          actions.openDayInspector(exp.id, d.date);
        } else {
          actions.toggleExperimentCheckin(exp.id, nextSt, { dateOverride: d.date });
        }
      });

      const dot = makeDotCircle(normSt, isHealthDot);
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
  else rightBits.push(exp.ready_for_verdict ? "Ready to review" : "Trial window complete");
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
  const pendingSessionsByKey = buildPendingSessionCountMap();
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
      const queuedSessionCount = pendingSessionsByKey.get(`${exp.id}:${todayIso}`) || 0;
      const needsCheckin = isSession
        ? (exp.today_sessions || []).length + queuedSessionCount === 0
        : !effectiveStatus;
      const needsAction = needsCheckin || Boolean(exp.ready_for_verdict);

      const card = document.createElement("article");
      card.className = needsAction ? "exp-active-card is-needs-action" : "exp-active-card";

      const headerBtn = document.createElement("button");
      headerBtn.type = "button";
      headerBtn.className = "exp-card-header-btn exp-title-link";
      headerBtn.addEventListener("click", () => actions.openExperimentDetail(exp.id));

      const headerMain = document.createElement("span");
      headerMain.className = "exp-card-header-main";

      const titleLine = document.createElement("span");
      titleLine.className = "exp-card-title-line";
      const titleTxt = document.createElement("span");
      titleTxt.className = "exp-card-title";
      titleTxt.textContent = exp.title;
      titleLine.append(titleTxt);

      if (needsCheckin && !exp.ready_for_verdict && !isSession && exp.variable_config?.source !== "health") {
        const bChk = document.createElement("span");
        bChk.className = "badge badge-warn";
        bChk.textContent = "Check in today";
        titleLine.append(bChk);
      }

      headerMain.append(titleLine, buildCardFormulaLine(exp));

      const headerAside = document.createElement("span");
      headerAside.className = "exp-card-header-aside";
      const dayB = document.createElement("span");
      dayB.className = exp.ready_for_verdict
        ? "badge badge-warn num"
        : "badge badge-accent num";
      dayB.textContent = `Day ${exp.elapsed_days}/${exp.target_days}`;
      const chev = tbIcon("chevron-right", "sm");
      chev.classList.add("exp-card-chevron");
      headerAside.append(dayB, chev);

      headerBtn.append(headerMain, headerAside);

      const rule = document.createElement("p");
      rule.className = "exp-rule exp-card-rule-desktop";
      rule.textContent = exp.rule_text;

      card.append(headerBtn, rule, buildProgressBar(exp));

      const metric = exp.target_metric_spec || metricByKey(exp.target_metric);
      const isHealthVar = exp.variable_config?.source === "health" && !exp.today_manual_override;
      const metricAlreadyShown = Boolean(exp.target_metric && renderedMetricKeys.has(exp.target_metric));
      const useUnifiedHealth =
        !isSession &&
        isHealthVar &&
        (!metric || metric.source === "health" || metricAlreadyShown);

      let reviewPlaced = false;
      if (isSession) {
        card.append(buildSessionCaptureControl(exp));
      } else if (useUnifiedHealth) {
        const showOutcome = Boolean(metric && !metricAlreadyShown);
        if (showOutcome && exp.target_metric) renderedMetricKeys.add(exp.target_metric);
        card.append(buildUnifiedHealthStrip(exp, metric, { includeOutcomeReading: showOutcome }));
      } else {
        const inlineReview = Boolean(exp.ready_for_verdict && !exp.impact?.label);
        if (inlineReview) reviewPlaced = true;
        card.append(buildCheckinControls(exp, { includeDots: false, includeReviewBtn: inlineReview }));
        if (exp.target_metric && !renderedMetricKeys.has(exp.target_metric)) {
          const mCtrl = buildInlineMetricControl(exp);
          if (mCtrl) {
            renderedMetricKeys.add(exp.target_metric);
            card.append(mCtrl);
          }
        }
      }

      const signalStrip = buildSignalStrip(exp, {
        reviewAction:
          exp.ready_for_verdict && !reviewPlaced ? () => actions.openVerdictDialog(exp) : null,
      });
      if (signalStrip) {
        if (exp.ready_for_verdict) reviewPlaced = true;
        card.append(signalStrip);
      } else if (exp.ready_for_verdict && !reviewPlaced) {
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

      grid.append(card);
    } else {
      // Queued / Paused / Archived experiment card
      const card = document.createElement("article");
      card.className = "card stack-xs";

      const headerBtn = document.createElement("button");
      headerBtn.type = "button";
      headerBtn.className = "exp-card-header-btn exp-title-link";
      headerBtn.addEventListener("click", () => actions.openExperimentDetail(exp.id));

      const headerMain = document.createElement("span");
      headerMain.className = "exp-card-header-main";
      const titleTxt = document.createElement("span");
      titleTxt.className = "exp-card-title";
      titleTxt.textContent = exp.title;
      headerMain.append(titleTxt, buildCardFormulaLine(exp));

      const headerAside = document.createElement("span");
      headerAside.className = "exp-card-header-aside";
      const sb = document.createElement("span");
      sb.className = experimentStatusBadgeClass(exp.status);
      sb.textContent = experimentStatusLabel(exp.status);
      const chev = tbIcon("chevron-right", "sm");
      chev.classList.add("exp-card-chevron");
      headerAside.append(sb, chev);

      headerBtn.append(headerMain, headerAside);

      const rule = document.createElement("p");
      rule.className = "muted tiny";
      rule.textContent = exp.rule_text;
      card.append(headerBtn, rule);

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

function renderScedReplicationAndCaution(exp, metric) {
  const repBox = $("detail-replication-strip");
  const cauBox = $("detail-sced-caution");
  const imp = exp.impact || {};

  if (repBox) {
    repBox.replaceChildren();
    const pc = imp.parent_comparison;
    if (!pc) {
      repBox.hidden = true;
    } else {
      repBox.hidden = false;
      const left = document.createElement("div");
      left.className = "sced-rep-left";
      const badge = document.createElement("span");
      badge.className = "badge badge-accent";
      badge.textContent = "A-B-A-B Replication";
      const b1Btn = document.createElement("button");
      b1Btn.type = "button";
      b1Btn.className = "inline-link-btn num";
      const b1Bits = [];
      if (pc.parent_shift_display) b1Bits.push(pc.parent_shift_display);
      else if (pc.parent_evidence_badge) b1Bits.push(pc.parent_evidence_badge);
      if (pc.parent_nap_pct != null) b1Bits.push(`${pc.parent_nap_pct}% NAP`);
      b1Btn.textContent = `Original (B1): ${b1Bits.join(" · ") || pc.parent_title}`;
      b1Btn.addEventListener("click", () =>
        actions.openExperimentDetail(pc.parent_id, { returnTo: state.detailReturnView }),
      );
      left.append(badge, b1Btn);

      const right = document.createElement("strong");
      right.className = `tiny num ${pc.replicated ? "delta-pos" : "muted"}`;
      if (pc.current_shift_display) {
        const napPart = pc.current_nap_pct != null ? ` · ${pc.current_nap_pct}% NAP` : "";
        right.textContent = pc.replicated
          ? `Re-test (B2) replicated: ${pc.current_shift_display}${napPart}`
          : `Re-test (B2): ${pc.current_shift_display}${napPart}`;
      } else {
        right.textContent = `Re-test (B2): gathering data (${pc.current_on_days || 0}d)`;
      }
      repBox.append(left, right);
    }
  }

  if (cauBox) {
    cauBox.replaceChildren();
    let msg = "";
    const outCount = Array.isArray(imp.outlier_dates) ? imp.outlier_dates.length : 0;
    const medDiff = imp.median_delta;
    const meanDiff = imp.delta;
    if (imp.baseline_trending_favorable && imp.baseline_slope != null) {
      const slopeTxt = fmtSignedShift(imp.baseline_slope, metric);
      msg = `Baseline was already trending favorably (${slopeTxt}/day) before Day 1. Hold off crediting this variable until a reversal or longer hold confirms it.`;
    } else if (
      outCount > 0 &&
      medDiff != null &&
      meanDiff != null &&
      Math.abs(Number(medDiff) - Number(meanDiff)) >= 0.15
    ) {
      const fav = imp.nap_counts?.favorable;
      const tot = imp.nap_counts?.total;
      const tail =
        fav != null && tot
          ? ` ${fav} of ${tot} trial days beat baseline median (NAP ${imp.nap_pct}%).`
          : "";
      msg = `${outCount} extreme outlier ${outCount === 1 ? "day" : "days"} pulled the raw mean (${fmtSignedShift(meanDiff, metric)}) away from the median (${fmtSignedShift(medDiff, metric)}).${tail}`;
    }

    if (!msg) {
      cauBox.hidden = true;
    } else {
      cauBox.hidden = false;
      const txt = document.createElement("span");
      txt.textContent = msg;
      cauBox.append(tbIcon("info", "sm"), txt);
    }
  }
}

function renderComparisonStrip(exp, metric) {
  const box = $("detail-chart-comparison");
  if (!box) return;
  box.replaceChildren();
  const imp = exp.impact || {};
  const isSession = exp.cadence === "session";
  const statMode = state.detailStatMode === "mean" ? "mean" : "median";
  const statWord = statMode === "median" ? "Median" : "Mean";
  const hasOnOff = imp.on_avg != null && imp.off_avg != null;
  const hasSplit = Boolean(imp.timing_insight?.summary);
  const showingScatter = imp.chart_mode === "scatter" && state.detailChartView !== "secondary";

  if (!hasOnOff && !hasSplit) {
    box.hidden = true;
    return;
  }
  box.hidden = false;

  if (hasSplit && showingScatter) {
    box.className = "comparison-strip evidence-grid";
    const sp = imp.timing_insight;
    const dir = imp.target_direction || metric?.direction || "higher";
    const spDelta = Number(sp.delta);
    const spFav = dir === "lower" ? spDelta < 0 : spDelta > 0;
    const deltaCls =
      Math.abs(spDelta) < 0.05 ? "tb-delta-flat" : spFav ? "tb-delta-pos" : "tb-delta-neg";
    const cells = [
      {
        k: sp.is_time ? `Before ${sp.cutoff_label} (${sp.low_n}d)` : `Below ${sp.cutoff_label} (${sp.low_n}d)`,
        v: fmtMetricVal(sp.low_avg, metric),
        sub: "Lower half",
      },
      {
        k: sp.is_time ? `After ${sp.cutoff_label} (${sp.high_n}d)` : `${sp.cutoff_label}+ (${sp.high_n}d)`,
        v: fmtMetricVal(sp.high_avg, metric),
        sub: "Upper half",
      },
      {
        k: "Split Shift",
        delta: fmtSignedShift(spDelta, metric),
        deltaCls,
        sub: sp.is_time ? "Later vs earlier" : "Higher vs lower",
      },
      {
        k: "Correlation",
        v: imp.pearson_r != null ? `r = ${imp.pearson_r >= 0 ? "+" : ""}${imp.pearson_r.toFixed(2)}` : "—",
        sub: `${(imp.scatter_points || []).length} paired days`,
      },
    ];
    for (const c of cells) {
      const cell = document.createElement("div");
      cell.className = "evidence-cell";
      const kl = document.createElement("span");
      kl.className = "evidence-k";
      kl.textContent = c.k;
      cell.append(kl);
      if (c.delta != null) {
        const dl = document.createElement("span");
        dl.className = `${c.deltaCls} num`;
        dl.textContent = c.delta;
        cell.append(dl);
      } else {
        const vl = document.createElement("strong");
        vl.className = "evidence-v num";
        vl.textContent = c.v;
        cell.append(vl);
      }
      if (c.sub) {
        const sl = document.createElement("span");
        sl.className = "evidence-sub num";
        sl.textContent = c.sub;
        cell.append(sl);
      }
      box.append(cell);
    }
    return;
  }

  if (hasOnOff) {
    box.className = "comparison-strip evidence-grid";
    const bLvl = statMode === "median" ? (imp.on_median ?? imp.on_avg) : imp.on_avg;
    const aLvl = statMode === "median" ? (imp.off_median ?? imp.off_avg) : imp.off_avg;
    const shiftVal =
      statMode === "median"
        ? (imp.median_delta ?? imp.delta)
        : imp.delta;
    const altShiftVal =
      statMode === "median" ? imp.delta : imp.median_delta;
    const dir = imp.target_direction || metric?.direction || "higher";
    const shiftNum = shiftVal != null ? Number(shiftVal) : 0;
    const isFavorable = dir === "lower" ? shiftNum < 0 : shiftNum > 0;
    const isFlat = imp.status === "flat" || Math.abs(shiftNum) < 0.01;
    const deltaCls = imp.baseline_trending_favorable
      ? "tb-delta-flat is-caution"
      : isFlat
        ? "tb-delta-flat"
        : isFavorable
          ? "tb-delta-pos"
          : "tb-delta-neg";

    // Cell 1: Phase B (or With)
    const c1 = document.createElement("div");
    c1.className = "evidence-cell";
    const k1 = document.createElement("span");
    k1.className = "evidence-k";
    k1.textContent = isSession
      ? `With · ${statWord} (${imp.on_days})`
      : `Phase B · Trial ${statWord} (${imp.on_days}d)`;
    const v1 = document.createElement("strong");
    v1.className = "evidence-v num";
    v1.textContent = fmtMetricVal(bLvl, metric);
    const s1 = document.createElement("span");
    s1.className = "evidence-sub num";
    s1.textContent = fmtIqrRange(imp.on_q1, imp.on_q3, metric) || `${imp.on_days} readings`;
    c1.append(k1, v1, s1);

    // Cell 2: Phase A (or Without)
    const c2 = document.createElement("div");
    c2.className = "evidence-cell";
    const k2 = document.createElement("span");
    k2.className = "evidence-k";
    k2.textContent = isSession
      ? `Without · ${statWord} (${imp.off_days})`
      : `Phase A · ${imp.baseline_label} (${imp.off_days}d)`;
    const v2 = document.createElement("strong");
    v2.className = "evidence-v num";
    v2.textContent = fmtMetricVal(aLvl, metric);
    const s2 = document.createElement("span");
    s2.className = "evidence-sub num";
    s2.textContent = fmtIqrRange(imp.off_q1, imp.off_q3, metric) || `${imp.off_days} readings`;
    c2.append(k2, v2, s2);

    // Cell 3: Level Shift (toolbox-core .tb-delta-*)
    const c3 = document.createElement("div");
    c3.className = "evidence-cell";
    const k3 = document.createElement("span");
    k3.className = "evidence-k";
    k3.textContent = `Level Shift (${statWord})`;
    const d3 = document.createElement("span");
    d3.className = `${deltaCls} num`;
    d3.textContent = fmtSignedShift(shiftVal, metric);
    const s3 = document.createElement("span");
    s3.className = "evidence-sub num";
    s3.textContent =
      altShiftVal != null
        ? `${statMode === "median" ? "Mean" : "Median"} diff: ${fmtSignedShift(altShiftVal, metric)}`
        : "";
    c3.append(k3, d3, s3);

    // Cell 4: Consistency (NAP % + toolbox-core .tb-stacked-bar)
    const c4 = document.createElement("div");
    c4.className = "evidence-cell";
    const k4 = document.createElement("span");
    k4.className = "evidence-k";
    k4.textContent = "Consistency (NAP)";
    const napRow = document.createElement("div");
    napRow.className = "nap-head-row";
    const napPct = imp.nap_pct;
    const v4 = document.createElement("strong");
    v4.className = "evidence-v num";
    v4.textContent = napPct != null ? `${napPct}%` : "—";
    napRow.append(v4);
    if (napPct != null) {
      const nb = document.createElement("span");
      const napLabel = imp.baseline_trending_favorable
        ? "Trend caveat"
        : napPct >= 80
          ? "Strong"
          : napPct >= 66
            ? "Moderate"
            : "Overlap";
      nb.className =
        imp.baseline_trending_favorable || napPct < 66
          ? "badge badge-warn"
          : napPct >= 80
            ? "badge badge-ok"
            : "badge";
      nb.textContent = napLabel;
      napRow.append(nb);
    }
    c4.append(k4, napRow);

    const nc = imp.nap_counts;
    if (nc && nc.total > 0) {
      const bar = document.createElement("div");
      bar.className = "tb-stacked-bar sced-nap-bar";
      bar.setAttribute(
        "aria-label",
        `${nc.favorable} above, ${nc.tied} tied, ${nc.unfavorable} below baseline median`,
      );
      const mkSeg = (cnt, colorVar) => {
        if (!cnt) return;
        const seg = document.createElement("span");
        seg.className = "tb-stacked-seg";
        seg.style.setProperty("--seg", `${((cnt / nc.total) * 100).toFixed(1)}%`);
        seg.style.setProperty("--seg-color", colorVar);
        bar.append(seg);
      };
      mkSeg(nc.favorable, "var(--tb-viz-done)");
      mkSeg(nc.tied, "var(--muted)");
      mkSeg(nc.unfavorable, "var(--warm)");
      c4.append(bar);

      const s4 = document.createElement("span");
      s4.className = "evidence-sub num";
      const noun = isSession ? "blocks" : "days";
      s4.textContent = `${nc.favorable}/${nc.total} ${noun} beat A median`;
      c4.append(s4);
    }

    box.append(c1, c2, c3, c4);
  }
}

export function renderDetailView() {
  const exp = experimentById(state.activeExperimentId);
  if (!exp) return;

  const backLbl = $("detail-back-label");
  if (backLbl) {
    backLbl.textContent = state.detailReturnView === "habits" ? "Habits" : "Experiments";
  }

  const analytics = state.dashboard?.analytics;
  const linkedRem = (state.reminders || []).find((r) => r.target_id === exp.id) || null;
  const metric = exp.target_metric_spec || metricByKey(exp.target_metric);
  const isSession = exp.cadence === "session";
  const chartMode = exp.impact?.chart_mode || (isSession ? "session_compare" : "timeseries");

  // Mobile hero title & structured two-row subtitle (day/status pill + formula row)
  const mobTitle = $("detail-mobile-title");
  if (mobTitle) mobTitle.textContent = exp.title;
  const mobSub = $("detail-mobile-sub");
  if (mobSub) {
    mobSub.replaceChildren();
    const metaRow = document.createElement("div");
    metaRow.className = "detail-mobile-meta";
    const dayPill = document.createElement("span");
    dayPill.className = `${experimentStatusBadgeClass(exp.status)} num`;
    dayPill.textContent =
      exp.status === "active"
        ? `Day ${exp.elapsed_days} of ${exp.target_days}`
        : experimentStatusLabel(exp.status);
    metaRow.append(dayPill);
    mobSub.append(metaRow, buildCardFormulaLine(exp));
  }

  const openReminderForExp = () =>
    actions.openReminderDialog({
      targetType: exp.status === "playbook" ? "habit" : "experiment",
      targetId: exp.id,
      title: exp.title,
      body: exp.rule_text || "",
      url: exp.status === "playbook" ? "/#tab=habits" : `/#tab=experiments&exp=${exp.id}`,
      existingReminder: linkedRem,
    });

  const confirmDeleteExp = async () => {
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
  };

  // 1) Header actions (Primary CTA visible everywhere; secondary actions in overflow menu on <=640px)
  const actsBox = $("detail-header-actions");
  if (actsBox) {
    actsBox.replaceChildren();

    const remBtn = document.createElement("button");
    remBtn.type = "button";
    if (linkedRem) {
      remBtn.className = linkedRem.enabled
        ? "btn btn-reminder-active btn-sm detail-desktop-action"
        : "btn btn-secondary btn-sm detail-desktop-action";
      const lbl = linkedRem.enabled
        ? formatReminderSchedule(linkedRem, { compact: true })
        : `${formatClock(linkedRem.time_hhmm)} (paused)`;
      setBtnLabel(remBtn, lbl, { icon: "bell" });
    } else {
      remBtn.className = "btn btn-secondary btn-sm detail-desktop-action";
      setBtnLabel(remBtn, "Remind", { icon: "bell" });
    }
    remBtn.addEventListener("click", openReminderForExp);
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
        revBtn.className = exp.ready_for_verdict ? "btn btn-warm btn-sm" : "btn btn-secondary btn-sm";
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
    editBtn.className = "btn btn-ghost btn-sm detail-desktop-action";
    setBtnLabel(editBtn, "Edit");
    editBtn.addEventListener("click", () => actions.openEditExperimentDialog(exp));
    actsBox.append(editBtn);

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger-ghost btn-sm detail-desktop-action";
    setBtnLabel(delBtn, "Delete");
    delBtn.addEventListener("click", confirmDeleteExp);
    actsBox.append(delBtn);

    // Mobile overflow menu (<=640px) — keeps Remind, Backfill, Edit, and destructive Delete safely tucked
    const overflow = document.createElement("details");
    overflow.className = "habit-overflow detail-mobile-overflow";
    const summary = document.createElement("summary");
    summary.className = "btn-icon";
    summary.setAttribute("aria-label", `More actions for ${exp.title}`);
    summary.append(tbIcon("more", "sm"));

    const menu = document.createElement("div");
    menu.className = "habit-overflow-menu";
    const addOverflowItem = (label, onClick, { danger = false } = {}) => {
      const b = document.createElement("button");
      b.type = "button";
      if (danger) b.className = "is-danger";
      b.textContent = label;
      b.addEventListener("click", () => {
        overflow.open = false;
        onClick();
      });
      menu.append(b);
    };
    addOverflowItem(
      linkedRem
        ? `Reminder (${formatReminderSchedule(linkedRem, { compact: true })})`
        : "Set reminder",
      openReminderForExp,
    );
    addOverflowItem(isSession ? "Backfill session" : "Backfill missed day", () => {
      const todayIso = localDateIso();
      if (isSession) {
        actions.openSessionInspector(exp.id, null, shiftDate(todayIso, -1));
      } else {
        const recent = [...(exp.recent_dates || [])].reverse();
        const missed = recent.find((d) => d.date < todayIso && !d.status);
        actions.openDayInspector(exp.id, missed ? missed.date : shiftDate(todayIso, -1), {
          forceOverride: true,
        });
      }
    });
    addOverflowItem(
      exp.status === "playbook" ? "Edit habit" : "Edit experiment",
      () => actions.openEditExperimentDialog(exp),
    );
    addOverflowItem("Delete", confirmDeleteExp, { danger: true });
    overflow.append(summary, menu);
    actsBox.append(overflow);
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
      actRow.className = "confound-actions";
      for (const ov of overlaps) {
        if (ov.status === "active") {
          const pauseBtn = document.createElement("button");
          pauseBtn.type = "button";
          pauseBtn.className = "btn btn-secondary btn-sm confound-pause-btn";
          setBtnLabel(pauseBtn, "Pause overlapping trial");
          pauseBtn.title = `Pause "${ov.title}"`;
          pauseBtn.setAttribute("aria-label", `Pause overlapping trial ${ov.title}`);
          pauseBtn.addEventListener("click", () =>
            quickUpdateExperiment(
              ov.id,
              { status: "shelved" },
              { toastMessage: `Paused "${ov.title}" to isolate this trial` },
            ),
          );
          actRow.append(pauseBtn);
        }

        const viewBtn = document.createElement("button");
        viewBtn.type = "button";
        viewBtn.className = "btn btn-ghost btn-sm";
        setBtnLabel(viewBtn, overlaps.length > 1 ? ov.title : "View");
        viewBtn.title = ov.shared_days > 0 ? `${ov.title} (${ov.shared_days}d overlap)` : ov.title;
        viewBtn.addEventListener("click", () => actions.openExperimentDetail(ov.id));
        actRow.append(viewBtn);
      }
      cfBox.append(actRow);
    }
  }

  // 4) Adaptive Chart Card (SCED Phase-Change / Scatter / With-vs-Without + Timeline)
  const chartCard = $("detail-chart-card");
  const chartWrap = $("detail-chart-wrap");
  const chartTitle = $("detail-chart-title");
  const chartSub = $("detail-chart-sub");
  const statBar = $("detail-stat-mode-bar");
  const statMedBtn = $("detail-stat-median");
  const statMeanBtn = $("detail-stat-mean");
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
    renderScedReplicationAndCaution(exp, metric);
    renderComparisonStrip(exp, metric);

    const showingScatter = chartMode === "scatter" && state.detailChartView !== "secondary";
    const showStatToggle =
      !showingScatter &&
      exp.impact?.on_avg != null &&
      exp.impact?.off_avg != null;
    if (statBar) statBar.hidden = !showStatToggle;
    if (statMedBtn && statMeanBtn) {
      statMedBtn.setAttribute("aria-pressed", String(state.detailStatMode !== "mean"));
      statMeanBtn.setAttribute("aria-pressed", String(state.detailStatMode === "mean"));
    }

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

    const noteDates = new Set(
      (exp.recent_checkins || [])
        .filter((r) => r.note && String(r.note).trim())
        .map((r) => r.date),
    );
    const onSelectDay = (isoDate) => actions.openDayInspector(exp.id, isoDate);

    if (chartMode === "session_compare") {
      if (chartTitle) {
        chartTitle.textContent = `${exp.variable_config?.label || exp.title} vs ${metric?.label || "Outcome"}`;
      }
      if (chartSub) {
        chartSub.textContent =
          state.detailChartView === "secondary"
            ? "Chronological session blocks · Tap any dot to edit its field note."
            : "Side-by-side With vs Without comparison · Tap any dot to edit its field note.";
      }
      renderSessionCompareChart(chartWrap, exp, metric, {
        mode: state.detailChartView === "secondary" ? "timeline" : "compare",
        onSelectSession: (s) => actions.openSessionInspector(exp.id, s),
      });
    } else if (showingScatter) {
      if (chartTitle) {
        chartTitle.textContent = `${exp.variable_config?.label || "Input"} vs ${metric?.label || "Outcome"}`;
      }
      if (chartSub) {
        const bits = [];
        if (Number(metric?.lag_days) >= 1) bits.push("Next-morning outcome (+1d)");
        if (usesHealth) bits.push("Synced from Health");
        bits.push("Tap any dot to inspect or attach a note");
        chartSub.textContent = bits.join(" · ");
      }
      renderScatterChart(chartWrap, exp, metric, {
        onSelectDate: onSelectDay,
        selectedDate: state.inspector.expId === exp.id ? state.inspector.date : "",
      });
    } else if (targetSeries) {
      if (chartTitle) {
        const baseName = targetSeries.unit
          ? `${targetSeries.label} (${targetSeries.unit})`
          : targetSeries.label;
        chartTitle.textContent = `${baseName} — Phase A vs Phase B`;
      }
      if (chartSub) {
        const bits = [];
        if (Number(targetSeries.lag_days) >= 1) bits.push("Next-morning (+1d lag)");
        if (usesHealth) bits.push("Synced from Health");
        if (exp.start_date) bits.push(`Phase change at ${prettyShortDate(exp.impact?.phase_change_date || exp.start_date)}`);
        bits.push("Tap any day to inspect or backfill");
        chartSub.textContent = bits.join(" · ");
      }
      if (targetSeries.type === "scale_1_3") {
        renderScaleTrendChart(chartWrap, [targetSeries], state.windowDays, {
          onSelectDate: onSelectDay,
          overlayExperiment: exp,
          overlapDates: exp.overlap_dates || [],
          statMode: state.detailStatMode,
          noteDates,
          selectedDate: state.inspector.expId === exp.id ? state.inspector.date : "",
        });
      } else {
        renderContinuousChart(chartWrap, targetSeries, {
          onSelectDate: onSelectDay,
          overlayExperiment: exp,
          overlapDates: exp.overlap_dates || [],
          statMode: state.detailStatMode,
          noteDates,
          selectedDate: state.inspector.expId === exp.id ? state.inspector.date : "",
        });
      }
    } else {
      chartCard.hidden = true;
    }
  }

  // 5) Recent Sessions OR Check-Ins & Paired Outcomes (clickable rows + lab-notebook note captions)
  const ciHeading = $("detail-checkins-heading");
  const ciList = $("detail-checkins-list");
  const ciMeta = $("detail-checkins-meta");
  const backfillLbl = $("detail-backfill-btn-lbl");
  if (backfillLbl) {
    backfillLbl.textContent = isSession ? "Backfill session" : "Backfill missed day";
  }

  if (ciList) {
    ciList.replaceChildren();
    if (isSession) {
      if (ciHeading) ciHeading.textContent = "Recent Sessions";
      const sessRows = [...(exp.impact?.session_stats?.sessions || [])].reverse().slice(0, 24);
      if (ciMeta) ciMeta.textContent = sessRows.length ? `${sessRows.length} logged · Tap row to edit note` : "";
      if (!sessRows.length) {
        const p = document.createElement("p");
        p.className = "muted small-note";
        p.textContent = "No sessions yet. Pick With or Without above and tap a rating.";
        ciList.append(p);
      } else {
        for (const s of sessRows) {
          const row = document.createElement("div");
          row.className = "checkin-log-row checkin-session-row";

          const mainBtn = document.createElement("button");
          mainBtn.type = "button";
          mainBtn.className = "checkin-row-trigger";
          mainBtn.addEventListener("click", () => actions.openSessionInspector(exp.id, s));

          const topLine = document.createElement("div");
          topLine.className = "checkin-row-top";

          const left = document.createElement("div");
          left.className = "exp-meta-row";
          const dt = document.createElement("strong");
          dt.className = "tiny num";
          dt.textContent = `${prettyShortDate(s.date)}${s.time_label ? ` · ${formatClock(s.time_label)}` : ""}`;
          const b = document.createElement("span");
          b.className = s.exposure === "without" ? "badge" : "badge badge-accent";
          b.textContent = s.exposure === "without" ? "Without" : "With";
          left.append(dt, b);

          const valEl = document.createElement("strong");
          valEl.className = "tiny num";
          valEl.textContent =
            metric?.type === "scale_1_3"
              ? `${metric.label}: ${metric.options?.[String(Math.round(s.outcome_num))] || s.outcome_num}`
              : fmtMetricVal(s.outcome_num, metric);
          topLine.append(left, valEl);
          mainBtn.append(topLine);

          if (s.note && String(s.note).trim()) {
            const noteEl = document.createElement("div");
            noteEl.className = "checkin-note-caption";
            noteEl.textContent = s.note;
            mainBtn.append(noteEl);
          }

          const delBtn = document.createElement("button");
          delBtn.type = "button";
          delBtn.className = "btn-icon";
          delBtn.setAttribute("aria-label", "Remove session");
          delBtn.append(makeUiIcon("close", "ui-icon-sm"));
          delBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            actions.deleteExperimentSession(exp.id, s.id);
          });

          row.append(mainBtn, delBtn);
          ciList.append(row);
        }
      }
    } else {
      if (ciHeading) ciHeading.textContent = "Recent Check-Ins";
      const rows = (exp.recent_checkins || []).slice(0, 20);
      if (ciMeta) ciMeta.textContent = rows.length ? `${exp.recent_checkins.length} logged · Tap row to inspect or add note` : "";
      if (!rows.length) {
        const p = document.createElement("p");
        p.className = "muted small-note";
        p.textContent = "No check-ins yet. Tap Backfill missed day to log past entries.";
        ciList.append(p);
      } else {
        for (const r of rows) {
          const row = document.createElement("button");
          row.type = "button";
          row.className = "checkin-log-row is-clickable";
          row.addEventListener("click", () => actions.openDayInspector(exp.id, r.date));

          const topLine = document.createElement("div");
          topLine.className = "checkin-row-top";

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
          topLine.append(left, right);
          row.append(topLine);

          if (r.note && String(r.note).trim()) {
            const noteEl = document.createElement("div");
            noteEl.className = "checkin-note-caption";
            noteEl.textContent = r.note;
            row.append(noteEl);
          }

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

  // 7) Mobile segmented workbench state (Overview | Analysis | Log)
  const logCount = isSession
    ? (exp.impact?.session_stats?.sessions || []).length
    : (exp.recent_checkins || []).length;
  const logTabLbl = $("detail-tab-log-lbl");
  if (logTabLbl) {
    logTabLbl.textContent = logCount > 0 ? `Log (${logCount})` : "Log";
  }
  const hasAnalysisContent = Boolean(
    (chartCard && !chartCard.hidden) || (sigCard && !sigCard.hidden),
  );
  if (state.detailMobileTab === "analysis" && !hasAnalysisContent) {
    state.detailMobileTab = "overview";
  }
  const panelDetail = $("panel-detail");
  if (panelDetail) {
    panelDetail.dataset.mobileTab = state.detailMobileTab || "analysis";
  }
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#detail-mobile-tabs [data-detail-tab]")
  )) {
    btn.setAttribute("aria-pressed", String(btn.dataset.detailTab === state.detailMobileTab));
  }
}

// ── VIEW 2: HABITS LIST — CALM CARDS, 7-DAY BACKFILL & FRANKLIN WEEKLY LEDGER ──

function buildFranklinLedgerTable(habits, todayIso, pendingCheckinByKey, { printable = false } = {}) {
  const days =
    habits[0]?.recent_dates?.length === 7
      ? habits[0].recent_dates.map((d) => d.date)
      : Array.from({ length: 7 }, (_, i) => shiftDate(todayIso, i - 6));

  const tbl = document.createElement("table");
  tbl.className = printable ? "ledger-table is-printable" : "ledger-table";

  const thead = document.createElement("thead");
  const htr = document.createElement("tr");
  const thHabit = document.createElement("th");
  thHabit.scope = "col";
  thHabit.textContent = "Habit";
  htr.append(thHabit);

  for (const iso of days) {
    const th = document.createElement("th");
    th.scope = "col";
    if (iso === todayIso) th.className = "is-today-col";
    th.textContent = shortWeekdayLabel(iso);
    htr.append(th);
  }

  const thRhythm = document.createElement("th");
  thRhythm.scope = "col";
  thRhythm.textContent = "21d Rhythm";
  htr.append(thRhythm);
  thead.append(htr);

  const tbody = document.createElement("tbody");
  const dayCounts = Array.from({ length: days.length }, () => 0);

  for (const habit of habits) {
    const tr = document.createElement("tr");
    const nameTh = document.createElement("th");
    nameTh.scope = "row";
    const titleEl = document.createElement("div");
    titleEl.className = "ledger-habit-name";
    titleEl.textContent = habit.title;
    const subEl = document.createElement("div");
    subEl.className = "tiny muted ledger-habit-sub";
    subEl.textContent =
      habit.variable_config?.source === "health"
        ? "Auto-synced from Health"
        : habit.evidence_badge
          ? habit.evidence_badge
          : "Standalone habit";
    nameTh.append(titleEl, subEl);
    tr.append(nameTh);

    const recentMap = new Map((habit.recent_dates || []).map((d) => [d.date, d]));
    days.forEach((iso, idx) => {
      const td = document.createElement("td");
      td.className = iso === todayIso ? "ledger-day-cell is-today-col" : "ledger-day-cell";
      const rec = recentMap.get(iso) || { date: iso, status: "", source: "" };
      const qDot = pendingCheckinByKey.get(`${habit.id}:${iso}`);
      const st = qDot !== undefined ? (qDot === "clear" ? "" : qDot) : rec.status || "";
      const normSt = st === "on_track" ? "done" : st;
      if (normSt === "done" || normSt === "partial") dayCounts[idx] += 1;
      const isHealthDot = qDot === undefined && rec.source === "health" && normSt === "done";

      if (printable) {
        const mark = document.createElement("span");
        mark.className = "ledger-print-mark";
        mark.append(makeDotCircle(normSt, isHealthDot));
        td.append(mark);
      } else {
        const nextSt = nextDotCheckinStatus(normSt);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = iso === todayIso ? "ledger-cell-btn is-today" : "ledger-cell-btn";
        btn.title = `${habit.title} · ${prettyShortDate(iso)}: ${st || "unlogged"} (tap to set ${nextSt})`;
        btn.setAttribute(
          "aria-label",
          `${habit.title} ${prettyShortDate(iso)}: ${st || "unlogged"}. Activate to mark ${nextSt}.`,
        );
        const dayLbl = document.createElement("span");
        dayLbl.className = "ledger-cell-day";
        dayLbl.setAttribute("aria-hidden", "true");
        dayLbl.textContent = shortWeekdayLabel(iso);
        btn.append(makeDotCircle(normSt, isHealthDot), dayLbl);
        btn.addEventListener("click", () => {
          actions.toggleExperimentCheckin(habit.id, nextSt, { dateOverride: iso });
        });
        td.append(btn);
      }
      tr.append(td);
    });

    const rTd = document.createElement("td");
    rTd.className = "num ledger-rhythm-cell";
    const pct = Number(habit.rolling_consistency_21d ?? 0);
    const badge = document.createElement("span");
    badge.className =
      habit.quiet_drift
        ? "badge badge-warn num"
        : pct >= 75
          ? "badge badge-ok num"
          : "badge num";
    badge.textContent = `${pct}%`;
    rTd.append(badge);
    tr.append(rTd);
    tbody.append(tr);
  }

  const tfoot = document.createElement("tfoot");
  const ftr = document.createElement("tr");
  const fLbl = document.createElement("td");
  fLbl.className = "muted ledger-foot-label";
  fLbl.textContent = "Daily coverage";
  ftr.append(fLbl);

  const lowThresh = Math.max(1, Math.floor(habits.length * 0.35));
  dayCounts.forEach((cnt, idx) => {
    const td = document.createElement("td");
    const isToday = days[idx] === todayIso;
    const cls = ["num", "ledger-foot-count"];
    if (isToday) cls.push("is-today-col");
    else if (cnt <= lowThresh) cls.push("ledger-low-day");
    td.className = cls.join(" ");
    td.textContent = `${cnt}/${habits.length}`;
    ftr.append(td);
  });

  const avgPct = habits.length
    ? Math.round(habits.reduce((acc, h) => acc + Number(h.rolling_consistency_21d ?? 0), 0) / habits.length)
    : 0;
  const avgTd = document.createElement("td");
  avgTd.className = "num muted ledger-foot-avg";
  avgTd.textContent = `21d Avg ${avgPct}%`;
  ftr.append(avgTd);
  tfoot.append(ftr);

  tbl.append(thead, tbody, tfoot);
  return { table: tbl, days, dayCounts };
}

function renderHabitsPocketSheet(habits, todayIso, pendingCheckinByKey) {
  const sheet = $("habits-pocket-sheet");
  if (!sheet) return;
  sheet.replaceChildren();
  if (!habits.length) return;

  const startIso = shiftDate(todayIso, -6);
  const head = document.createElement("header");
  head.className = "tb-print-header";
  const h1 = document.createElement("h2");
  h1.className = "pocket-sheet-title";
  h1.textContent = "Habits — Weekly Pocket Ledger";
  const range = document.createElement("span");
  range.className = "tiny muted num";
  range.textContent = `${prettyShortDate(startIso)} – ${prettyShortDate(todayIso)}`;
  head.append(h1, range);

  const { table } = buildFranklinLedgerTable(habits, todayIso, pendingCheckinByKey, { printable: true });

  const notes = document.createElement("div");
  notes.className = "pocket-sheet-notes tb-print-keep";
  const nTitle = document.createElement("div");
  nTitle.className = "tiny muted";
  nTitle.textContent = "Weekly reflection & cues";
  notes.append(nTitle);
  for (let i = 0; i < 3; i += 1) {
    const line = document.createElement("div");
    line.className = "pocket-sheet-rule-line";
    notes.append(line);
  }

  sheet.append(head, table, notes);
}

function renderHabitCard(habit, todayIso, pendingCheckinByKey) {
  const queuedToday = pendingCheckinByKey.get(`${habit.id}:${todayIso}`);
  const effectiveStatus =
    queuedToday !== undefined
      ? queuedToday === "clear"
        ? ""
        : queuedToday
      : habit.today_status;
  const isHealthVar = habit.variable_config?.source === "health";
  const linkedRem = (state.reminders || []).find((r) => r.target_id === habit.id) || null;

  const card = document.createElement("article");
  card.className = "card habit-card";

  // Build overflow menu to sit cleanly in card header beside title
  const overflow = document.createElement("details");
  overflow.className = "habit-overflow";
  const summary = document.createElement("summary");
  summary.className = "btn-icon";
  summary.setAttribute("aria-label", `More actions for ${habit.title}`);
  summary.append(tbIcon("more", "sm"));

  const menu = document.createElement("div");
  menu.className = "habit-overflow-menu";

  const addMenuAction = (label, onClick, { danger = false } = {}) => {
    const b = document.createElement("button");
    b.type = "button";
    if (danger) b.className = "is-danger";
    b.textContent = label;
    b.addEventListener("click", () => {
      overflow.open = false;
      onClick();
    });
    menu.append(b);
  };

  addMenuAction(
    habit.active_retest_id ? "View re-test" : habit.has_trial_evidence ? "Re-test impact" : "Test impact",
    () => {
      if (habit.active_retest_id) {
        actions.openExperimentDetail(habit.active_retest_id, { returnTo: "habits" });
      } else {
        startHabitRetest(habit);
      }
    },
  );
  addMenuAction("Inspect & backfill", () => actions.openDayInspector(habit.id, todayIso));
  addMenuAction("Edit habit", () => actions.openEditHabitDialog(habit));
  addMenuAction("Pause", () =>
    quickUpdateExperiment(habit.id, { status: "shelved" }, { toastMessage: `Paused "${habit.title}"` }),
  );
  addMenuAction(
    "Delete",
    async () => {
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
    },
    { danger: true },
  );
  overflow.append(summary, menu);

  const head = document.createElement("div");
  head.className = "exp-card-head habit-card-head";
  const headMain = document.createElement("div");
  headMain.className = "habit-head-main";
  const title = document.createElement("h2");
  title.className = "exp-title";
  title.textContent = habit.title;

  const badges = document.createElement("div");
  badges.className = "exp-meta-row";
  const rb = rhythmBadgeSpec(habit);
  const rhythmEl = document.createElement("span");
  rhythmEl.className = rb.cls;
  rhythmEl.textContent = rb.text;
  badges.append(rhythmEl);

  const eb = document.createElement("span");
  eb.className = "badge";
  eb.textContent = effortDisplay(habit.effort || habit.lift);
  badges.append(eb);
  headMain.append(title, badges);
  head.append(headMain, overflow);
  card.append(head);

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

  if (habit.quiet_drift) {
    const nudge = document.createElement("div");
    nudge.className = "drift-nudge";
    const msg = document.createElement("span");
    msg.textContent = "Quiet last 2 weeks";
    const cta = document.createElement("button");
    cta.type = "button";
    cta.className = "inline-link-btn drift-nudge-cta";
    cta.textContent = "Adjust cue";
    cta.addEventListener("click", () => {
      if (habit.active_retest_id) {
        actions.openExperimentDetail(habit.active_retest_id, { returnTo: "habits" });
      } else {
        actions.openEditHabitDialog(habit);
      }
    });
    nudge.append(msg, cta);
    card.append(nudge);
  }

  const strip = document.createElement("div");
  strip.className = "habit-action-strip";

  const left = document.createElement("div");
  left.className = "habit-strip-left";

  const renderManualTodayToggle = () => {
    const didBtn = document.createElement("button");
    didBtn.type = "button";
    didBtn.className =
      effectiveStatus === "done" ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";
    didBtn.setAttribute("aria-pressed", String(effectiveStatus === "done"));
    setBtnLabel(didBtn, effectiveStatus === "done" ? "Done today" : "Did today", {
      icon: effectiveStatus === "done" ? "check" : "",
    });
    didBtn.addEventListener("click", () =>
      actions.toggleExperimentCheckin(habit.id, effectiveStatus === "done" ? "clear" : "done", {
        dateOverride: todayIso,
        loggedTime: habit.track_time ? habit.today_time || localTimeHHMM() : "",
      }),
    );
    left.append(didBtn);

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
      left.append(timeWrap);
    }

    if (isHealthVar && habit.today_manual_override) {
      const revertBtn = document.createElement("button");
      revertBtn.type = "button";
      revertBtn.className = "inline-link-btn";
      revertBtn.textContent = "Use Health";
      revertBtn.addEventListener("click", () =>
        actions.toggleExperimentCheckin(habit.id, "clear", { dateOverride: todayIso }),
      );
      left.append(revertBtn);
    }
  };

  if (isHealthVar && !habit.today_manual_override) {
    const pill = document.createElement("span");
    const isMissed = effectiveStatus === "skipped";
    const isGood = effectiveStatus === "done" || effectiveStatus === "on_track";
    pill.className = isMissed
      ? "health-var-pill is-missed num"
      : isGood
        ? "health-var-pill is-ok num"
        : "health-var-pill num";
    pill.textContent = habit.today_display
      ? `From Health: ${habit.today_display}`
      : isGood
        ? "From Health: On track"
        : "From Health: Waiting for log";
    left.append(pill);

    const ovBtn = document.createElement("button");
    ovBtn.type = "button";
    ovBtn.className = "inline-link-btn";
    ovBtn.textContent = "Override";
    ovBtn.addEventListener("click", () =>
      actions.openDayInspector(habit.id, todayIso, { forceOverride: true }),
    );
    left.append(ovBtn);
  } else {
    renderManualTodayToggle();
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
    remBtn.className = "btn btn-ghost btn-sm";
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
  left.append(remBtn);

  // Right: 7-day recent_dates dot strip + calm <details> overflow menu
  const right = document.createElement("div");
  right.className = "habit-strip-right";

  const dots = document.createElement("div");
  dots.className = "dot-strip";
  dots.setAttribute("role", "group");
  dots.setAttribute("aria-label", `${habit.title} last 7 days`);
  for (const d of habit.recent_dates || []) {
    const qDot = pendingCheckinByKey.get(`${habit.id}:${d.date}`);
    const st = qDot !== undefined ? (qDot === "clear" ? "" : qDot) : d.status || "";
    const normSt = st === "on_track" ? "done" : st;
    const isHealthDot = qDot === undefined && d.source === "health" && normSt === "done";
    const nextSt = nextDotCheckinStatus(normSt);

    const dotBtn = document.createElement("button");
    dotBtn.type = "button";
    dotBtn.className = `day-dot-btn${d.date === todayIso ? " is-selected" : ""}`;
    dotBtn.title = `${prettyShortDate(d.date)}: ${st || "unlogged"} (tap to set ${nextSt})`;
    dotBtn.setAttribute(
      "aria-label",
      `${habit.title} ${prettyShortDate(d.date)}: ${st || "unlogged"}. Activate to mark ${nextSt}.`,
    );
    dotBtn.addEventListener("click", () => {
      actions.toggleExperimentCheckin(habit.id, nextSt, { dateOverride: d.date });
    });

    const lbl = document.createElement("span");
    lbl.className = "day-dot-label";
    lbl.setAttribute("aria-hidden", "true");
    lbl.textContent = weekdayLetter(d.date);
    dotBtn.append(makeDotCircle(normSt, isHealthDot), lbl);
    dots.append(dotBtn);
  }

  right.append(dots);
  strip.append(left, right);
  card.append(strip);
  return card;
}

export function renderHabitsView() {
  const listBox = $("habits-list");
  const toolbar = $("habits-toolbar");
  const summaryEl = $("habits-weekly-summary");
  if (!listBox) return;
  listBox.replaceChildren();
  const analytics = state.dashboard?.analytics;
  const habits = (analytics?.experiments || []).filter((e) => e.status === "playbook");

  if (!habits.length) {
    if (toolbar) toolbar.hidden = true;
    const sheet = $("habits-pocket-sheet");
    if (sheet) sheet.replaceChildren();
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

  if (toolbar) toolbar.hidden = false;
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#habits-layout-switch [data-habits-layout]")
  )) {
    btn.setAttribute("aria-pressed", String(btn.dataset.habitsLayout === state.habitsLayout));
  }

  let weekDone = 0;
  const weekTotal = habits.length * 7;
  for (const h of habits) {
    for (const d of h.recent_dates || []) {
      const qDot = pendingCheckinByKey.get(`${h.id}:${d.date}`);
      const st = qDot !== undefined ? (qDot === "clear" ? "" : qDot) : d.status || "";
      if (st === "done" || st === "partial" || st === "on_track") weekDone += 1;
    }
  }
  if (summaryEl) {
    const pct = weekTotal ? Math.round((weekDone / weekTotal) * 100) : 0;
    summaryEl.textContent = `${weekDone}/${weekTotal} (${pct}%)`;
  }

  renderHabitsPocketSheet(habits, todayIso, pendingCheckinByKey);

  if (state.habitsLayout === "ledger") {
    const card = document.createElement("section");
    card.className = "card ledger-card";
    const scroll = document.createElement("div");
    scroll.className = "ledger-scroll";
    scroll.tabIndex = 0;
    scroll.setAttribute("role", "region");
    scroll.setAttribute("aria-label", "Weekly habits ledger");
    const { table } = buildFranklinLedgerTable(habits, todayIso, pendingCheckinByKey);
    scroll.append(table);
    card.append(scroll);
    listBox.append(card);
  } else {
    for (const habit of habits) {
      listBox.append(renderHabitCard(habit, todayIso, pendingCheckinByKey));
    }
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
    document.querySelectorAll("#detail-mobile-tabs [data-detail-tab]")
  )) {
    btn.addEventListener("click", () => {
      const nextTab = btn.dataset.detailTab || "analysis";
      state.detailMobileTab = nextTab;
      const panel = $("panel-detail");
      if (panel) panel.dataset.mobileTab = nextTab;
      for (const other of /** @type {NodeListOf<HTMLElement>} */ (
        document.querySelectorAll("#detail-mobile-tabs [data-detail-tab]")
      )) {
        other.setAttribute("aria-pressed", String(other === btn));
      }
    });
  }

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#detail-stat-mode-bar [data-stat-mode]")
  )) {
    btn.addEventListener("click", () => {
      state.detailStatMode = btn.dataset.statMode === "mean" ? "mean" : "median";
      renderDetailView();
    });
  }

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#detail-chart-mode-bar [data-chart-view]")
  )) {
    btn.addEventListener("click", () => {
      state.detailChartView = btn.dataset.chartView || "primary";
      renderDetailView();
    });
  }

  $("detail-backfill-btn")?.addEventListener("click", () => {
    const exp = experimentById(state.activeExperimentId);
    if (!exp) return;
    const todayIso = localDateIso();
    if (exp.cadence === "session") {
      actions.openSessionInspector(exp.id, null, shiftDate(todayIso, -1));
      return;
    }
    // Find the most recent unlogged past day in the last 7 days, or default to yesterday
    const recent = [...(exp.recent_dates || [])].reverse();
    const missed = recent.find((d) => d.date < todayIso && !d.status);
    const target = missed ? missed.date : shiftDate(todayIso, -1);
    actions.openDayInspector(exp.id, target, { forceOverride: true });
  });

  $("detail-sync-health-btn")?.addEventListener("click", () =>
    actions.syncHealthNow($("detail-sync-health-btn")),
  );

  $("detail-signals-ask-btn")?.addEventListener("click", () => {
    const exp = experimentById(state.activeExperimentId);
    const lbl = exp?.target_metric_label || "";
    actions.openAdvisorWithPrompt(buildTagSignalsPrompt(lbl));
  });

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#habits-layout-switch [data-habits-layout]")
  )) {
    btn.addEventListener("click", () => {
      state.habitsLayout = btn.dataset.habitsLayout === "ledger" ? "ledger" : "cards";
      try {
        localStorage.setItem("habits.layout", state.habitsLayout);
      } catch {
        /* ignore */
      }
      renderHabitsView();
    });
  }

  $("habits-print-ledger-btn")?.addEventListener("click", () => {
    const sheet = $("habits-pocket-sheet");
    if (!sheet || !sheet.childElementCount) {
      showToast("Add a habit first to print your weekly pocket card.", { tone: "warm" });
      return;
    }
    printSection(sheet, { title: "Habits — Weekly Pocket Ledger" });
  });

  $("habits-mobile-print-btn")?.addEventListener("click", () => {
    const det = /** @type {HTMLDetailsElement | null} */ ($("habits-toolbar-overflow"));
    if (det) det.open = false;
    $("habits-print-ledger-btn")?.click();
  });

  // Close open Habit overflow <details> menus on outside click or Escape
  document.addEventListener("click", (ev) => {
    const target = ev.target instanceof Element ? ev.target : null;
    for (const det of /** @type {NodeListOf<HTMLDetailsElement>} */ (
      document.querySelectorAll("details.habit-overflow[open]")
    )) {
      if (!target || !det.contains(target)) {
        det.open = false;
      }
    }
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape") return;
    for (const det of /** @type {NodeListOf<HTMLDetailsElement>} */ (
      document.querySelectorAll("details.habit-overflow[open]")
    )) {
      det.open = false;
    }
  });
}
