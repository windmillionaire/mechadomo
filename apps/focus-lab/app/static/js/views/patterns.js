import { copyText, makeUiIcon, renderMarkdown } from "toolbox-ui";
import { renderPostDoseChart, renderTrendChart } from "../../charts.js";
import {
  buildMedComparePrompt,
  buildMoodWatchPrompt,
  buildPostDosePrompt,
  buildPrescriberQuestionsPrompt,
  buildTagSignalsPrompt,
} from "../advisor.js";
import { apiJson, downloadExport } from "../api.js";
import { $, setBtnLabel, showToast } from "../dom.js";
import {
  FACET_SLOTS,
  MED_TYPE_TEXT,
  fmtDelta,
  fmtScore,
  localDateIso,
  prettyShortDate,
  titleCaseLabel,
} from "../format.js";
import { actions, facetSpec, hasAnyMedActivity, state } from "../state.js";

function renderCrashFingerprint(cfp) {
  const box = $("crash-fingerprint-box");
  if (!box) return;
  box.replaceChildren();
  if (!cfp?.has_signal) {
    box.hidden = true;
    return;
  }
  box.hidden = false;

  const head = document.createElement("div");
  head.className = "crash-fp-head";

  const topRow = document.createElement("div");
  topRow.className = "exp-meta-row";
  const badge = document.createElement("span");
  badge.className = "badge badge-warn";
  badge.textContent = "Crash / Wear-Off Fingerprint";
  topRow.append(badge);
  if (cfp.typical_clock_window) {
    const cw = document.createElement("span");
    cw.className = "badge num";
    cw.textContent = `Typical: ${cfp.typical_clock_window}`;
    topRow.append(cw);
  }
  if (cfp.typical_post_dose_window) {
    const pdw = document.createElement("span");
    pdw.className = "badge num";
    pdw.textContent = `${cfp.typical_post_dose_window} Post-Dose`;
    topRow.append(pdw);
  }
  const viewDropsBtn = document.createElement("button");
  viewDropsBtn.type = "button";
  viewDropsBtn.className = "inline-link-btn crash-fp-link";
  const dropsLabel = document.createElement("span");
  dropsLabel.textContent = `View ${cfp.drop_pulses} ${cfp.drop_pulses === 1 ? "entry" : "entries"}`;
  viewDropsBtn.append(dropsLabel, makeUiIcon("arrow-right"));
  viewDropsBtn.addEventListener("click", () => actions.drillDownTimelineFromPatterns({ crash: true }));
  head.append(topRow, viewDropsBtn);
  box.append(head);

  if (cfp.summary) {
    const p = document.createElement("p");
    p.className = "crash-fp-summary";
    p.textContent = cfp.summary;
    box.append(p);
  }

  if (cfp.top_tags?.length) {
    const tagsWrap = document.createElement("div");
    tagsWrap.className = "crash-fp-tags-wrap";
    const lbl = document.createElement("div");
    lbl.className = "tiny muted";
    lbl.textContent = "Co-occurring tags";
    const tagsRow = document.createElement("div");
    tagsRow.className = "chip-row compact-chips";
    for (const t of cfp.top_tags) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip-btn chip-btn-xs num";
      btn.textContent = `${t.label} (${t.crash_pct}% vs ${t.baseline_pct}%)`;
      btn.title = `Filter timeline to crash/wear-off entries tagged "${t.label}"`;
      btn.addEventListener("click", () =>
        actions.drillDownTimelineFromPatterns({ crash: true, tag: t.tag }),
      );
      tagsRow.append(btn);
    }
    tagsWrap.append(lbl, tagsRow);
    box.append(tagsWrap);
  }
}

function populateTrendOverlaySelect(experiments) {
  const sel = $("chart-exp-overlay-select");
  if (!sel) return;
  const eligible = (experiments || []).filter((e) => Array.isArray(e.done_dates) && e.done_dates.length > 0);
  const statusRank = { active: 0, playbook: 1, shelved: 2, archived: 3 };
  eligible.sort(
    (a, b) =>
      (statusRank[a.status] ?? 9) - (statusRank[b.status] ?? 9) ||
      (b.done_dates?.length || 0) - (a.done_dates?.length || 0),
  );

  sel.replaceChildren();
  const noneOpt = document.createElement("option");
  noneOpt.value = "";
  noneOpt.textContent = eligible.length ? "Overlay experiment…" : "No experiment check-ins yet";
  sel.append(noneOpt);

  for (const exp of eligible) {
    const opt = document.createElement("option");
    opt.value = exp.id;
    const prefix = exp.status === "active" ? "Active: " : "";
    opt.textContent = `${prefix}${exp.title} (${exp.done_dates.length}d)`;
    sel.append(opt);
  }
  sel.disabled = eligible.length === 0;

  if (state.overlayExperimentId && eligible.some((e) => e.id === state.overlayExperimentId)) {
    sel.value = state.overlayExperimentId;
  } else {
    state.overlayExperimentId = "";
    sel.value = "";
  }
}

function renderMedAdherenceStrips(byMedication, series) {
  if (!Array.isArray(byMedication) || !byMedication.length || !Array.isArray(series) || !series.length) {
    return null;
  }
  const wrap = document.createElement("div");
  wrap.className = "adherence-section";

  const subH = document.createElement("div");
  subH.className = "med-subhead";
  subH.style.margin = "0.2rem 0 0";
  subH.textContent = `Adherence strips (last ${series.length}d · click any day)`;
  wrap.append(subH);

  for (const bm of byMedication) {
    const medNameLower = String(bm.med_name || "").toLowerCase();
    const row = document.createElement("div");
    row.className = "adherence-row";

    const takenCount = series.filter((pt) =>
      (pt.med_names_taken || []).some((n) => String(n).toLowerCase() === medNameLower),
    ).length;
    const pct = Math.round((100 * takenCount) / Math.max(1, series.length));

    const head = document.createElement("div");
    head.className = "adherence-head";
    const nameEl = document.createElement("strong");
    nameEl.textContent = bm.med_name;
    const statEl = document.createElement("span");
    statEl.className = "muted num";
    statEl.textContent = `${takenCount}/${series.length}d · ${pct}%`;
    head.append(nameEl, statEl);

    const strip = document.createElement("div");
    strip.className = "adherence-strip";
    strip.setAttribute("role", "group");
    strip.setAttribute("aria-label", `${bm.med_name} adherence across last ${series.length} days`);

    for (const pt of series) {
      const isTaken = (pt.med_names_taken || []).some((n) => String(n).toLowerCase() === medNameLower);
      const isSkipped =
        !isTaken &&
        (pt.skipped_med_names || []).some((n) => String(n).toLowerCase() === medNameLower);
      const cell = document.createElement("button");
      cell.type = "button";
      cell.className = `adherence-cell ${isTaken ? "is-taken" : isSkipped ? "is-skipped" : "is-empty"}`;
      const statusLbl = isTaken ? "Took" : isSkipped ? "Skipped" : "Unlogged";
      cell.title = `${prettyShortDate(pt.date)} — ${bm.med_name}: ${statusLbl}`;
      cell.setAttribute("aria-label", `${prettyShortDate(pt.date)}, ${bm.med_name}: ${statusLbl}. Open day's entries.`);
      cell.addEventListener("click", () => actions.jumpToDateOnLog(pt.date));
      strip.append(cell);
    }

    row.append(head, strip);
    wrap.append(row);
  }
  return wrap;
}

function renderMedComparison(mc, series = []) {
  const box = $("med-compare-body");
  box.replaceChildren();
  const headingEl = $("med-compare-heading");
  const isMulti = Boolean(mc?.multi_med || (mc?.by_medication?.length || 0) >= 2);
  if (headingEl) {
    headingEl.textContent = isMulti ? "Medications & Combinations" : "Meds vs. No-Med Days";
  }

  if (!mc || (mc.med.days === 0 && mc.no_med.days === 0 && !(mc.by_medication?.length))) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "Log medication taps (Took / Skipped) to compare focus and mood with vs. without each medication.";
    box.append(p);
    return;
  }

  if (isMulti && mc.by_medication?.length) {
    const grid = document.createElement("div");
    grid.className = "med-grid";

    for (const bm of mc.by_medication) {
      const card = document.createElement("div");
      card.className = "stat-box";

      const head = document.createElement("div");
      head.className = "med-stat-head";
      const h = document.createElement("h3");
      h.textContent = bm.med_name;
      head.append(h);
      if (bm.med_type_label || bm.med_type) {
        const pill = document.createElement("span");
        pill.className = "badge med-type-pill";
        pill.textContent = MED_TYPE_TEXT[bm.med_type] || bm.med_type_label || titleCaseLabel(bm.med_type);
        head.append(pill);
      }
      card.append(head);

      const subParts = [`Taken ${bm.days_taken ?? bm.days}d`];
      if (bm.days_skipped) subParts.push(`Skipped ${bm.days_skipped}d`);
      else if (bm.without?.days) subParts.push(`Without ${bm.without.days}d`);
      if (bm.wearing_off_count) subParts.push(`${bm.wearing_off_count} wear-off`);
      if (bm.crash_count) subParts.push(`${bm.crash_count} crash`);
      if (bm.avg_hours_to_drop != null) subParts.push(`~${bm.avg_hours_to_drop}h duration`);
      const sub = document.createElement("p");
      sub.className = "med-stat-sub";
      sub.textContent = subParts.join(" · ");
      card.append(sub);

      const withB = bm.with || bm;
      const withoutB = bm.without || { days: 0 };
      const hasCompare = (withoutB.days || 0) > 0;

      const activeSlots = FACET_SLOTS.filter((slot) => facetSpec(slot).enabled !== false);
      const slotsToShow = activeSlots.length ? activeSlots : FACET_SLOTS;
      for (const key of slotsToShow) {
        const mLabel = facetSpec(key).label;
        const wVal = withB[key];
        const oVal = withoutB[key];
        const r = document.createElement("div");
        r.className = "metric-row";
        const k = document.createElement("span");
        k.className = "muted";
        k.textContent = mLabel;

        const v = document.createElement("span");
        v.className = "metric-compare";
        if (hasCompare) {
          const strong = document.createElement("strong");
          strong.textContent = fmtScore(wVal);
          const vs = document.createElement("span");
          vs.className = "muted tiny";
          vs.textContent = `vs ${fmtScore(oVal)}`;
          v.append(strong, vs);
          if (wVal != null && oVal != null) {
            const delta = Math.round((wVal - oVal) * 100) / 100;
            if (Math.abs(delta) >= 0.1) {
              const dEl = document.createElement("span");
              dEl.className = `tiny ${delta > 0 ? "delta-pos" : "delta-neg"}`;
              dEl.textContent = fmtDelta(delta);
              v.append(dEl);
            }
          }
        } else {
          const strong = document.createElement("strong");
          strong.textContent = wVal != null ? `${fmtScore(wVal)} / 3` : "—";
          v.append(strong);
        }
        r.append(k, v);
        card.append(r);
      }
      grid.append(card);
    }
    box.append(grid);

    if (mc.combinations?.length >= 2) {
      const subH = document.createElement("div");
      subH.className = "med-subhead";
      subH.textContent = "Daily combinations";
      box.append(subH);

      const comboWrap = document.createElement("div");
      comboWrap.className = "stack-xs";
      for (const combo of mc.combinations) {
        const row = document.createElement("div");
        row.className = "signal-row";
        const left = document.createElement("span");
        left.textContent = `${combo.label} (${combo.days}d)`;
        const right = document.createElement("span");
        right.className = "muted num signal-metrics";
        const comboSlots = FACET_SLOTS.filter((slot) => facetSpec(slot).enabled !== false);
        right.textContent = (comboSlots.length ? comboSlots : FACET_SLOTS)
          .map((slot) => `${facetSpec(slot).label} ${fmtScore(combo[slot])}`)
          .join(" · ");
        row.append(left, right);
        comboWrap.append(row);
      }
      box.append(comboWrap);
    }
  } else {
    const grid = document.createElement("div");
    grid.className = "med-grid";

    for (const [label, bucket] of [
      [`Med days (${mc.med.days})`, mc.med],
      [`No-med days (${mc.no_med.days})`, mc.no_med],
    ]) {
      const card = document.createElement("div");
      card.className = "stat-box";
      const h = document.createElement("h3");
      h.textContent = label;
      card.append(h);
      const activeSlots = FACET_SLOTS.filter((slot) => facetSpec(slot).enabled !== false);
      const slotsToShow = activeSlots.length ? activeSlots : FACET_SLOTS;
      for (const slot of slotsToShow) {
        const mLabel = facetSpec(slot).label;
        const val = bucket[slot];
        const r = document.createElement("div");
        r.className = "metric-row";
        const k = document.createElement("span");
        k.className = "muted";
        k.textContent = mLabel;
        const v = document.createElement("strong");
        v.textContent = val != null ? `${fmtScore(val)} / 3` : "—";
        r.append(k, v);
        card.append(r);
      }
      grid.append(card);
    }
    box.append(grid);

    if (mc.by_medication?.length) {
      const perMed = document.createElement("div");
      perMed.className = "stack-xs";
      perMed.style.marginTop = "0.7rem";
      for (const bm of mc.by_medication) {
        const row = document.createElement("div");
        row.className = "signal-row";
        const left = document.createElement("span");
        const countBits = [`${bm.days_taken ?? bm.days}d`];
        if (bm.days_skipped) countBits.push(`${bm.days_skipped} skipped`);
        left.textContent = `${bm.med_name} (${countBits.join(", ")})`;
        const right = document.createElement("span");
        right.className = "muted num signal-metrics";
        const medSlots = FACET_SLOTS.filter((slot) => facetSpec(slot).enabled !== false);
        right.textContent = (medSlots.length ? medSlots : FACET_SLOTS)
          .map((slot) => `${facetSpec(slot).label} ${fmtScore(bm[slot])}`)
          .join(" · ");
        row.append(left, right);
        perMed.append(row);
      }
      box.append(perMed);
    }
  }

  const adherenceEl = renderMedAdherenceStrips(mc.by_medication, series);
  if (adherenceEl) box.append(adherenceEl);

  if (mc.top_feel_tags?.length) {
    const subH = document.createElement("div");
    subH.className = "med-subhead";
    subH.textContent = "Reported effects";
    box.append(subH);

    const wrap = document.createElement("div");
    wrap.className = "chip-row compact-chips";
    for (const t of mc.top_feel_tags) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip-btn chip-btn-xs";
      b.textContent = `${t.label} (${t.count}×)`;
      b.title = `View entries tagged "${t.label}" in timeline`;
      b.addEventListener("click", () =>
        actions.drillDownTimelineFromPatterns(t.tag === "crash" ? { crash: true } : { tag: t.tag }),
      );
      wrap.append(b);
    }
    box.append(wrap);
  }

  const insightRows = [];
  if (mc.avg_hours_to_drop != null) {
    insightRows.push({
      label: "Avg dose → wear-off / crash",
      value: `${Number(mc.avg_hours_to_drop).toFixed(1)} hrs`,
      tone: "",
    });
  }
  if (mc.med_protein_split?.sufficient) {
    const wp = mc.med_protein_split.with_protein;
    const np = mc.med_protein_split.without_protein;
    const fDiff = wp.focus != null && np.focus != null ? wp.focus - np.focus : 0;
    const mDiff = wp.mood != null && np.mood != null ? wp.mood - np.mood : 0;
    const fLbl = facetSpec("focus").label;
    const mLbl = facetSpec("mood").label;
    insightRows.push({
      label: `Med + protein (${wp.days}d vs ${np.days}d)`,
      value: `${fLbl} ${fmtScore(wp.focus)} vs ${fmtScore(np.focus)} · ${mLbl} ${fmtScore(wp.mood)} vs ${fmtScore(np.mood)}`,
      tone: fDiff + mDiff > 0.2 ? "pos" : fDiff + mDiff < -0.2 ? "neg" : "",
    });
  }
  if (mc.med_caffeine_split?.sufficient) {
    const wc = mc.med_caffeine_split.with_caffeine;
    const nc = mc.med_caffeine_split.without_caffeine;
    const mDiff = wc.mood != null && nc.mood != null ? wc.mood - nc.mood : 0;
    const mLbl = facetSpec("mood").label;
    const eLbl = facetSpec("energy").label;
    insightRows.push({
      label: `Med + caffeine (${wc.days}d vs ${nc.days}d)`,
      value: `${mLbl} ${fmtScore(wc.mood)} vs ${fmtScore(nc.mood)} · ${eLbl} ${fmtScore(wc.energy)} vs ${fmtScore(nc.energy)}`,
      tone: mDiff < -0.15 ? "neg" : mDiff > 0.15 ? "pos" : "",
    });
  }
  if (insightRows.length) {
    const subH = document.createElement("div");
    subH.className = "med-subhead";
    subH.textContent = "Timing & co-factor notes";
    box.append(subH);

    const list = document.createElement("div");
    list.className = "med-insights-list";
    for (const item of insightRows) {
      const r = document.createElement("div");
      r.className = "med-insight-row";
      const l = document.createElement("span");
      l.className = "med-insight-label";
      l.textContent = item.label;
      const v = document.createElement("span");
      v.className =
        item.tone === "pos"
          ? "num delta-pos"
          : item.tone === "neg"
            ? "num delta-neg"
            : "num muted";
      v.textContent = item.value;
      r.append(l, v);
      list.append(r);
    }
    box.append(list);
  }
}

export function renderPatternsTab() {
  const analytics = state.dashboard?.analytics;
  if (!analytics) return;

  const fSpec = facetSpec("focus");
  const mSpec = facetSpec("mood");
  const eSpec = facetSpec("energy");
  const fLbl = fSpec.label;
  const mLbl = mSpec.label;
  const eLbl = eSpec.label;
  const fShort = fLbl.slice(0, 1).toUpperCase();
  const mShort = mLbl.slice(0, 1).toUpperCase();
  const eShort = eLbl.slice(0, 1).toUpperCase();

  $("med-window-sub").textContent = `Last ${state.windowDays} days — comparing days with vs. without medication.`;
  $("trend-heading").textContent = `Last ${state.windowDays} Days`;

  const mw = analytics.mood_watch;
  $("mood-watch-banner").hidden = !mw?.active;
  if (mw?.active) $("mood-watch-text").textContent = mw.message;

  const energyToggle = $("chart-energy-toggle");
  if (energyToggle) {
    energyToggle.hidden = !eSpec.enabled;
    energyToggle.setAttribute("aria-pressed", String(state.showEnergySeries));
    setBtnLabel(energyToggle, `${eLbl} line`, { icon: state.showEnergySeries ? "check" : "plus" });
  }

  const showMedsSection = hasAnyMedActivity();
  const medCard = $("med-compare-card");
  const postDoseCard = $("post-dose-card");
  if (medCard) medCard.hidden = !showMedsSection;
  if (postDoseCard) postDoseCard.hidden = !showMedsSection;

  if (showMedsSection) {
    renderMedComparison(analytics.med_comparison, analytics.series);
    renderCrashFingerprint(analytics.crash_fingerprint);
    renderPostDoseChart($("post-dose-chart-wrap"), analytics.post_dose_curve, {
      showEnergy: state.showEnergySeries,
      onSelectCrash: () => actions.drillDownTimelineFromPatterns({ crash: true }),
      facetLabels: state.facetConfig?.facets,
    });
  }

  populateTrendOverlaySelect(analytics.experiments);
  const overlayExp = state.overlayExperimentId
    ? (analytics.experiments || []).find((e) => e.id === state.overlayExperimentId) || null
    : null;
  renderTrendChart($("trend-chart-wrap"), analytics.series, state.windowDays, {
    showEnergy: state.showEnergySeries,
    onSelectDate: (iso) => actions.jumpToDateOnLog(iso),
    overlayExperiment: overlayExp,
    facetLabels: state.facetConfig?.facets,
  });

  const todBox = $("tod-body");
  todBox.replaceChildren();
  const tod = analytics.time_of_day || {};
  const hasTod = ["morning", "afternoon", "evening"].some((k) => (tod[k]?.count || 0) > 0);
  if (!hasTod) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "Log entries across the day to see morning, afternoon, and evening averages.";
    todBox.append(p);
  } else {
    for (const [key, label] of [
      ["morning", "Morning"],
      ["afternoon", "Afternoon"],
      ["evening", "Evening"],
    ]) {
      const b = tod[key];
      if (!b || !b.count) continue;
      const row = document.createElement("button");
      row.type = "button";
      row.className = "signal-row signal-row-btn";
      row.title = `View ${label.toLowerCase()} entries in timeline`;
      row.addEventListener("click", () => actions.drillDownTimelineFromPatterns({ timeOfDay: key }));
      const left = document.createElement("span");
      left.textContent = `${label} (${b.count})`;
      const rightWrap = document.createElement("span");
      rightWrap.className = "signal-row-right";
      const right = document.createElement("span");
      right.className = "muted num signal-metrics";
      const metricBits = [];
      if (fSpec.enabled) metricBits.push(`${fShort} ${fmtScore(b.focus)}`);
      if (mSpec.enabled) metricBits.push(`${mShort} ${fmtScore(b.mood)}`);
      if (eSpec.enabled) metricBits.push(`${eShort} ${fmtScore(b.energy)}`);
      right.textContent = metricBits.join(" · ");
      const arrow = document.createElement("span");
      arrow.className = "signal-row-arrow";
      arrow.setAttribute("aria-hidden", "true");
      arrow.append(makeUiIcon("arrow-right"));
      rightWrap.append(right, arrow);
      row.append(left, rightWrap);
      todBox.append(row);
    }
  }

  const actCard = $("activity-card");
  const actBox = $("activity-body");
  actBox.replaceChildren();
  const acts = analytics.activity_signals || [];
  if (actCard) actCard.hidden = acts.length === 0;
  if (acts.length > 0) {
    const visibleActs = state.showAllActivities ? acts : acts.slice(0, 8);
    for (const a of visibleActs) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "signal-row signal-row-btn";
      row.title = `View entries for "${a.activity}" in timeline`;
      row.addEventListener("click", () => actions.drillDownTimelineFromPatterns({ activity: a.activity }));
      const left = document.createElement("span");
      left.textContent = `${a.activity} (${a.count})`;
      const rightWrap = document.createElement("span");
      rightWrap.className = "signal-row-right";
      const right = document.createElement("span");
      right.className = "muted num signal-metrics";
      const metricBits = [];
      if (fSpec.enabled) metricBits.push(`${fShort} ${fmtScore(a.focus)}`);
      if (mSpec.enabled) metricBits.push(`${mShort} ${fmtScore(a.mood)}`);
      if (eSpec.enabled) metricBits.push(`${eShort} ${fmtScore(a.energy)}`);
      right.textContent = metricBits.join(" · ");
      const arrow = document.createElement("span");
      arrow.className = "signal-row-arrow";
      arrow.setAttribute("aria-hidden", "true");
      arrow.append(makeUiIcon("arrow-right"));
      rightWrap.append(right, arrow);
      row.append(left, rightWrap);
      actBox.append(row);
    }
    if (acts.length > 8) {
      const toggleBtn = document.createElement("button");
      toggleBtn.type = "button";
      toggleBtn.className = "btn btn-ghost btn-sm expand-list-btn";
      toggleBtn.setAttribute("aria-expanded", String(state.showAllActivities));
      toggleBtn.textContent = state.showAllActivities ? "Show top 8" : `Show all (${acts.length})`;
      toggleBtn.addEventListener("click", () => {
        state.showAllActivities = !state.showAllActivities;
        renderPatternsTab();
      });
      actBox.append(toggleBtn);
    }
  }

  const sigBox = $("signals-body");
  sigBox.replaceChildren();
  const sigs = analytics.context_signals || [];
  if (!sigs.length) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "Correlations appear once tags have 2+ days with and 2+ days without.";
    sigBox.append(p);
  } else {
    const visibleSigs = state.showAllSignals ? sigs : sigs.slice(0, 8);
    for (const s of visibleSigs) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "signal-row signal-row-btn";
      row.title = `View entries tagged "${s.label}" in timeline`;
      row.addEventListener("click", () => actions.drillDownTimelineFromPatterns({ tag: s.tag }));
      const left = document.createElement("span");
      left.textContent = `${s.label} (${s.days_with}d)`;
      const rightWrap = document.createElement("span");
      rightWrap.className = "signal-row-right";
      const right = document.createElement("span");
      const parts = [];
      if (fSpec.enabled && s.focus_delta != null && Math.abs(s.focus_delta) >= 0.1) {
        parts.push(`${fLbl} ${fmtDelta(s.focus_delta)}`);
      }
      if (mSpec.enabled && s.mood_delta != null && Math.abs(s.mood_delta) >= 0.1) {
        parts.push(`${mLbl} ${fmtDelta(s.mood_delta)}`);
      }
      if (eSpec.enabled && s.energy_delta != null && Math.abs(s.energy_delta) >= 0.1) {
        parts.push(`${eLbl} ${fmtDelta(s.energy_delta)}`);
      }
      right.textContent = parts.join(" · ") || "Neutral";
      const mainDelta = (mSpec.enabled ? s.mood_delta || 0 : 0) + (fSpec.enabled ? s.focus_delta || 0 : 0);
      if (mainDelta > 0.15) right.className = "delta-pos num signal-metrics";
      else if (mainDelta < -0.15) right.className = "delta-neg num signal-metrics";
      else right.className = "muted num signal-metrics";
      const arrow = document.createElement("span");
      arrow.className = "signal-row-arrow";
      arrow.setAttribute("aria-hidden", "true");
      arrow.append(makeUiIcon("arrow-right"));
      rightWrap.append(right, arrow);
      row.append(left, rightWrap);
      sigBox.append(row);
    }
    if (sigs.length > 8) {
      const toggleBtn = document.createElement("button");
      toggleBtn.type = "button";
      toggleBtn.className = "btn btn-ghost btn-sm expand-list-btn";
      toggleBtn.setAttribute("aria-expanded", String(state.showAllSignals));
      toggleBtn.textContent = state.showAllSignals ? "Show top 8" : `Show all (${sigs.length})`;
      toggleBtn.addEventListener("click", () => {
        state.showAllSignals = !state.showAllSignals;
        renderPatternsTab();
      });
      sigBox.append(toggleBtn);
    }
  }
}

export async function loadDoctorSummary() {
  const target = $("summary-rendered");
  target.textContent = "Building summary...";
  try {
    const data = await apiJson(
      `/api/summary/prescriber?today=${encodeURIComponent(localDateIso())}&window_days=${state.windowDays}`,
    );
    state.summaryMarkdown = data.markdown || "";
    renderMarkdown(target, state.summaryMarkdown);
  } catch (err) {
    target.textContent = err.message;
  }
}

export function wirePatternsEvents() {
  $("chart-energy-toggle").addEventListener("click", () => {
    state.showEnergySeries = !state.showEnergySeries;
    renderPatternsTab();
  });
  $("chart-exp-overlay-select").addEventListener("change", (e) => {
    state.overlayExperimentId = e.target.value;
    renderPatternsTab();
  });
  $("mood-watch-ask-btn").addEventListener("click", () => actions.openAdvisorWithPrompt(buildMoodWatchPrompt()));
  $("med-compare-ask-btn").addEventListener("click", () => actions.openAdvisorWithPrompt(buildMedComparePrompt()));
  $("post-dose-ask-btn").addEventListener("click", () => actions.openAdvisorWithPrompt(buildPostDosePrompt()));
  $("signals-ask-btn").addEventListener("click", () => actions.openAdvisorWithPrompt(buildTagSignalsPrompt()));

  $("mood-watch-summary-btn").addEventListener("click", () => actions.switchTab("doctor"));
  $("doctor-draft-questions-btn").addEventListener("click", () =>
    actions.openAdvisorWithPrompt(buildPrescriberQuestionsPrompt()),
  );
  $("copy-summary-btn").addEventListener("click", async () => {
    const ok = await copyText(state.summaryMarkdown);
    showToast(ok ? "Summary copied" : "Select and copy text manually", { tone: ok ? "ok" : "warm" });
  });
  $("print-summary-btn").addEventListener("click", () => window.print());
  $("summary-export-json-btn").addEventListener("click", () => downloadExport("json"));
  $("summary-export-csv-btn").addEventListener("click", () => downloadExport("csv"));
}
