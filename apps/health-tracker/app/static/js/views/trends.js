/* Health Tracker — Trends Tab Charts, Correlations & Weekly Reviews */

import { flashAutofilled, openDialog, renderMarkdown, tbIcon } from "toolbox-ui";
import { renderBarChart, renderLineChart } from "../../charts.js";
import { openAdvisorWithPrompt } from "../advisor.js";
import { $, setButtonText } from "../dom.js";
import { formatStatusLabel, inferOutcomeLagDaysClient, isMetric, lbToDisplay } from "../format.js";
import { entryAutofillControllers } from "../modals/editors.js";
import { CORRELATION_EXPERIMENT_PRESETS, LB_PER_KG, LOWER_IS_BETTER_METRICS, state } from "../state.js";

export function openPrefilledInterventionDialog(corr) {
  const base = CORRELATION_EXPERIMENT_PRESETS[corr?.id] || {
    title: `Test: ${corr?.factor || "New habit"}`,
    rule_text: `Adjust ${corr?.factor || "daily routine"} consistently`,
    target_metric: corr?.outcome_key || "sleep_hours",
    target_direction: LOWER_IS_BETTER_METRICS.has(corr?.outcome_key) ? "lower" : "higher",
    auto_detect_rule: "",
    duration_days: 14,
  };
  $("intervention-form").reset();
  $("int-dialog-title").textContent = "Start Experiment";
  setButtonText($("if-submit-btn"), "Start Experiment");
  $("if-id").value = "";
  $("if-title").value = base.title;
  $("if-rule").value = base.rule_text;
  $("if-status").value = "testing";
  $("if-metric").value = base.target_metric;
  $("if-dir").value = base.target_direction;
  $("if-auto").value = base.auto_detect_rule || "";
  $("if-lag").value = String(
    corr?.lag_days
      ? Math.min(1, Number(corr.lag_days))
      : inferOutcomeLagDaysClient({
          target_metric: base.target_metric,
          auto_detect_rule: base.auto_detect_rule || "",
          title: base.title,
          rule_text: base.rule_text,
        }),
  );
  $("if-days").value = String(base.duration_days || 14);
  $("if-days-wrap").hidden = false;
  $("if-edit-extras").hidden = true;
  $("if-hyp").value = corr?.summary
    ? `Based on 90d correlation (${corr.factor} → ${corr.outcome_label}): ${corr.summary}`
    : "";
  entryAutofillControllers.intervention?.reset({
    mode: "manual",
    bannerText: "Prefilled from 90-day correlation — review & start.",
  });
  openDialog($("intervention-dialog"), { initialFocus: $("if-title") });
  flashAutofilled([$("if-title"), $("if-rule"), $("if-metric"), $("if-auto"), $("if-hyp")]);
}

export function renderBpChart(dash) {
  const series = dash?.series || [];
  const markers = dash?.markers || [];
  const prof = dash?.profile || {};
  const mode = state.bpChartMode || "all";

  let lines;
  let emptyText = "Not enough blood pressure readings yet.";
  if (mode === "am") {
    lines = [
      { key: "bp_sys_am", label: "Systolic (AM)", color: "var(--danger)", width: 2.2 },
      { key: "bp_dia_am", label: "Diastolic (AM)", color: "var(--accent)", width: 2.0 },
    ];
    emptyText = "No morning (AM) blood pressure readings in this timeframe.";
  } else if (mode === "pm") {
    lines = [
      { key: "bp_sys_pm", label: "Systolic (PM)", color: "var(--danger)", width: 2.2 },
      { key: "bp_dia_pm", label: "Diastolic (PM)", color: "var(--accent)", width: 2.0 },
    ];
    emptyText = "No afternoon / evening (PM) blood pressure readings in this timeframe.";
  } else {
    lines = [
      { key: "bp_systolic", label: "Systolic", color: "var(--danger)", width: 2.2 },
      { key: "bp_diastolic", label: "Diastolic", color: "var(--accent)", width: 2.0 },
    ];
  }

  renderLineChart($("chart-bp"), series, {
    ariaLabel: `Blood pressure trend (${mode.toUpperCase()})`,
    unit: "mmHg",
    targetLine: prof.target_bp_sys || 120,
    markers,
    emptyText,
    lines,
  });
}

export function renderSleepChart(dash) {
  const series = dash?.series || [];
  const markers = dash?.markers || [];
  const prof = dash?.profile || {};
  const mode = state.sleepChartMode || "duration";
  const titleEl = $("chart-sleep-title");
  const legendEl = $("chart-sleep-legend");

  if (mode === "recovery") {
    if (titleEl) titleEl.textContent = "Sleep Quality & Recovery";
    if (legendEl) {
      legendEl.replaceChildren();
      for (const [dotCls, txt] of [
        ["dot-purple", "Quality (/5)"],
        ["dot-danger", "RHR"],
        ["dot-accent", "HRV"],
      ]) {
        const dot = document.createElement("span");
        dot.className = `dot ${dotCls}`;
        legendEl.append(dot, document.createTextNode(`${txt} `));
      }
    }
    renderLineChart($("chart-sleep"), series, {
      ariaLabel: "Sleep quality, resting heart rate, and HRV trend",
      unit: "",
      rightYMin: 1,
      rightYMax: 5,
      markers,
      emptyText: "Log sleep quality, resting HR, or HRV to see recovery trends.",
      lines: [
        { key: "resting_hr", label: "Resting HR", color: "var(--danger)", width: 2.0, unit: "bpm" },
        { key: "hrv_ms", label: "HRV", color: "var(--accent)", width: 2.0, unit: "ms" },
        { key: "sleep_quality", label: "Quality", color: "var(--purple)", width: 2.2, axis: "right", unit: "/5" },
      ],
    });
    return;
  }

  if (titleEl) titleEl.textContent = "Sleep Duration (hrs)";
  if (legendEl) {
    legendEl.replaceChildren();
    const dot = document.createElement("span");
    dot.className = "dot dot-purple";
    legendEl.append(dot, document.createTextNode("Hours"));
  }
  renderLineChart($("chart-sleep"), series, {
    ariaLabel: "Sleep duration trend",
    unit: "hrs",
    targetLine: prof.target_sleep_hours || 7.5,
    markers,
    lines: [{ key: "sleep_hours", label: "Sleep", color: "var(--purple)", width: 2.2 }],
  });
}

export function renderTrendsTab(dash) {
  const corrsEl = $("correlations-grid");
  corrsEl.replaceChildren();
  const corrs = dash.correlations || [];
  if (!corrs.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent =
      "Log a couple weeks of varied days to unlock sample-size-guarded correlations (requires ≥4 observations in each group).";
    corrsEl.append(p);
  } else {
    for (const c of corrs) {
      const card = document.createElement("div");
      card.className = "corr-card";
      const top = document.createElement("div");
      top.className = "row-between";
      const title = document.createElement("strong");
      title.textContent = `${c.factor} → ${c.outcome_label}`;
      const pill = document.createElement("span");
      pill.className = `pill num ${c.favorable ? "pill-ok" : "pill-warn"}`;
      const unitSep = String(c.unit || "").startsWith("/") ? "" : " ";
      pill.textContent = `${c.delta > 0 ? "+" : ""}${c.delta}${unitSep}${c.unit}`;
      top.append(title, pill);

      const desc = document.createElement("div");
      desc.className = "muted";
      desc.style.fontSize = "0.84rem";
      desc.textContent = c.summary;

      const foot = document.createElement("div");
      foot.className = "row-between";
      const conf = document.createElement("span");
      conf.className = "tag-chip";
      conf.textContent = `${formatStatusLabel(c.confidence)} Signal${c.lag_days ? ` · +${c.lag_days}d lag` : ""}`;

      const footActs = document.createElement("div");
      footActs.className = "row-inline";
      const startBtn = document.createElement("button");
      startBtn.type = "button";
      startBtn.className = "btn btn-sm";
      startBtn.textContent = "Start Experiment";
      startBtn.addEventListener("click", () => openPrefilledInterventionDialog(c));

      const askBtn = document.createElement("button");
      askBtn.type = "button";
      askBtn.className = "btn btn-ai btn-sm";
      const askLbl = document.createElement("span");
      askLbl.textContent = "Analyze";
      askBtn.append(tbIcon("robot"), askLbl);
      askBtn.addEventListener("click", () => {
        openAdvisorWithPrompt(
          `Dig deeper into this pattern in my data: "${c.factor} → ${c.outcome_label} (${c.summary})". Is it confounded by anything else, and should I run an intervention?`,
        );
      });
      footActs.append(startBtn, askBtn);
      foot.append(conf, footActs);
      card.append(top, desc, foot);
      corrsEl.append(card);
    }
  }

  const series = dash.series || [];
  const markers = dash.markers || [];
  const prof = dash.profile || {};
  const metricUnits = isMetric(prof);
  const weightSeries = metricUnits
    ? series.map((d) => ({
        ...d,
        weight_disp: d.weight_lb != null ? Number((d.weight_lb / LB_PER_KG).toFixed(1)) : null,
        weight_ma7_disp: d.weight_ma7 != null ? Number((d.weight_ma7 / LB_PER_KG).toFixed(1)) : null,
      }))
    : series.map((d) => ({
        ...d,
        weight_disp: d.weight_lb,
        weight_ma7_disp: d.weight_ma7,
      }));

  renderLineChart($("chart-weight"), weightSeries, {
    ariaLabel: "Weight trend",
    unit: metricUnits ? "kg" : "lb",
    targetLine: lbToDisplay(prof.target_weight_lb, prof),
    markers,
    lines: [
      { key: "weight_disp", label: "Daily Weight", color: "var(--accent)", width: 1.6, pointRadius: 3 },
      { key: "weight_ma7_disp", label: "7-Day MA", color: "var(--warm)", width: 2.5, hidePoints: true },
    ],
  });

  renderBpChart(dash);
  renderSleepChart(dash);

  renderBarChart($("chart-activity"), series, {
    ariaLabel: "Daily active minutes",
    key: "active_min",
    label: "Active min",
    unit: "min",
    targetLine: 30,
    color: "var(--ok)",
    markers,
  });

  renderLineChart($("chart-checkin"), series, {
    ariaLabel: "Daily energy ratings trend",
    unit: "/5",
    yMin: 1,
    yMax: 5,
    markers,
    emptyText: "Log your Energy (1–5) during Evening Check-In to chart daily trends.",
    lines: [{ key: "energy", label: "Energy", color: "var(--ok)", width: 2.1 }],
  });

  // Saved weekly reviews
  const revList = $("weekly-reviews-list");
  revList.replaceChildren();
  const reviews = state.reviews || [];
  revList.hidden = !reviews.length;
  for (const rev of reviews) {
    const box = document.createElement("details");
    box.className = "playbook-item";
    const sum = document.createElement("summary");
    sum.className = "strong";
    sum.style.cursor = "pointer";
    sum.textContent = `Weekly Review — week ending ${rev.week_end_date}`;
    const body = document.createElement("div");
    body.className = "md-body";
    body.style.marginTop = "0.55rem";
    renderMarkdown(body, rev.content);
    box.append(sum, body);
    revList.append(box);
  }
}
