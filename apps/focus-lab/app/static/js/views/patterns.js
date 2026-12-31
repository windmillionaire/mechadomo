import { makeUiIcon, printSection, renderMarkdown } from "toolbox-ui";
import {
  renderClinicalSmallMultiples,
  renderCompactPostDoseChart,
  renderPostDoseChart,
  renderTrendChart,
} from "../../charts.js";
import {
  buildMedComparePrompt,
  buildMoodWatchPrompt,
  buildPostDosePrompt,
  buildPrescriberQuestionsPrompt,
  buildTagSignalsPrompt,
} from "../advisor.js";
import { apiJson } from "../api.js";
import { $, confirmAction, setBtnLabel, showToast } from "../dom.js";
import {
  FACET_SLOTS,
  MED_TYPE_TEXT,
  fmtDelta,
  fmtScore,
  formatClock,
  localDateIso,
  medDisplayName,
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
  subH.textContent = `Adherence (last ${series.length}d)`;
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
    strip.setAttribute("role", "img");
    strip.setAttribute(
      "aria-label",
      `${bm.med_name} adherence: ${takenCount} of ${series.length} days (${pct}%)`,
    );

    for (const pt of series) {
      const isTaken = (pt.med_names_taken || []).some((n) => String(n).toLowerCase() === medNameLower);
      const isSkipped =
        !isTaken &&
        (pt.skipped_med_names || []).some((n) => String(n).toLowerCase() === medNameLower);
      const cell = document.createElement("span");
      cell.className = `adherence-cell ${isTaken ? "is-taken" : isSkipped ? "is-skipped" : "is-empty"}`;
      const statusLbl = isTaken ? "Took" : isSkipped ? "Skipped" : "Unlogged";
      cell.title = `${prettyShortDate(pt.date)} — ${bm.med_name}: ${statusLbl}`;
      strip.append(cell);
    }

    row.append(head, strip);
    wrap.append(row);
  }
  return wrap;
}

function selectPatternsMedFilter(medId) {
  const nextId = String(medId || "");
  if (state.patternsMedId === nextId) return;
  state.patternsMedId = nextId;
  const sel = $("patterns-med-select");
  if (sel) sel.value = nextId;
  actions.loadDashboard();
}

function renderPatternsMedFilterControls(analytics) {
  const wrap = $("patterns-med-wrap");
  const sel = $("patterns-med-select");
  const banner = $("patterns-med-filter-banner");
  const meds = Array.isArray(state.medications) ? state.medications : [];
  const activeFilter = analytics?.active_med_filter || null;

  if (wrap && sel) {
    const prev = state.patternsMedId || "";
    sel.replaceChildren();
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = "All meds";
    sel.append(allOpt);

    const activeFirst = [...meds].sort((a, b) => Number(b.active) - Number(a.active));
    for (const m of activeFirst) {
      const opt = document.createElement("option");
      opt.value = m.id;
      const nm = medDisplayName(m);
      opt.textContent = Number(m.active) === 1 ? nm : `${nm} (paused)`;
      sel.append(opt);
    }

    const showFilter = meds.length >= 2 || Boolean(activeFilter);
    wrap.hidden = !showFilter;
    sel.value = prev && meds.some((m) => m.id === prev) ? prev : "";
  }

  if (banner) {
    banner.replaceChildren();
    if (!activeFilter) {
      banner.hidden = true;
    } else {
      banner.hidden = false;
      const daysN = Number(analytics?.coverage?.scoped_logged_days ?? analytics?.med_comparison?.med?.days ?? 0);
      const txt = document.createElement("span");
      txt.className = "tiny";
      const strong = document.createElement("strong");
      strong.textContent = activeFilter.name;
      txt.append(
        document.createTextNode("Filtered to "),
        strong,
        document.createTextNode(
          ` (${daysN} logged ${daysN === 1 ? "day" : "days"}) — stats and charts below focus on this medication.`,
        ),
      );
      const clearBtn = document.createElement("button");
      clearBtn.type = "button";
      clearBtn.className = "inline-link-btn";
      clearBtn.textContent = "Show all meds";
      clearBtn.addEventListener("click", () => selectPatternsMedFilter(""));
      banner.append(txt, clearBtn);
    }
  }
}

function renderMedComparison(mc, series = [], activeMedFilter = null) {
  const box = $("med-compare-body");
  box.replaceChildren();
  const headingEl = $("med-compare-heading");
  const isFiltered = Boolean(activeMedFilter?.id);
  const isMulti = Boolean(mc?.multi_med || (mc?.by_medication?.length || 0) >= 2);
  if (headingEl) {
    headingEl.textContent = isFiltered
      ? activeMedFilter.name
      : isMulti
        ? "Medications & Combinations"
        : "Meds vs. No-Med Days";
  }

  if (!mc || (mc.med.days === 0 && mc.no_med.days === 0 && !(mc.by_medication?.length))) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "Log medication status to compare med vs. no-med days.";
    box.append(p);
    return;
  }

  if (!isFiltered && isMulti && mc.by_medication?.length) {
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
      const headRight = document.createElement("div");
      headRight.className = "med-stat-head-right";
      if (bm.med_type_label || bm.med_type) {
        const pill = document.createElement("span");
        pill.className = "badge med-type-pill";
        pill.textContent = MED_TYPE_TEXT[bm.med_type] || bm.med_type_label || titleCaseLabel(bm.med_type);
        headRight.append(pill);
      }
      if (bm.med_id) {
        const filterBtn = document.createElement("button");
        filterBtn.type = "button";
        filterBtn.className = "inline-link-btn";
        filterBtn.textContent = "Filter";
        filterBtn.title = `Restrict Patterns to ${bm.med_name}`;
        filterBtn.addEventListener("click", () => selectPatternsMedFilter(bm.med_id));
        headRight.append(filterBtn);
      }
      head.append(headRight);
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

    const withLabel = isFiltered
      ? `With ${activeMedFilter.name} (${mc.med.days}d)`
      : `Med days (${mc.med.days})`;
    const withoutLabel = isFiltered
      ? `Without ${activeMedFilter.name} (${mc.no_med.days}d)`
      : `No-med days (${mc.no_med.days})`;

    for (const [label, bucket] of [
      [withLabel, mc.med],
      [withoutLabel, mc.no_med],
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

    if (!isFiltered && mc.by_medication?.length) {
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

  const adherenceMeds = isFiltered
    ? (mc.by_medication || []).filter((bm) => bm.med_id === activeMedFilter.id)
    : mc.by_medication;
  const adherenceEl = renderMedAdherenceStrips(adherenceMeds, series);
  if (adherenceEl) box.append(adherenceEl);

  if (isMulti && !isFiltered) {
    const pickable = (mc.by_medication || []).filter((bm) => bm.med_id);
    if (pickable.length) {
      const promptBox = document.createElement("div");
      promptBox.className = "med-multi-prompt";
      const lbl = document.createElement("span");
      lbl.className = "muted tiny";
      lbl.textContent = "Select a medication to view its reported effects, timing & co-factor notes:";
      const chips = document.createElement("div");
      chips.className = "chip-row compact-chips";
      for (const bm of pickable) {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "chip-btn chip-btn-xs";
        chip.textContent = bm.med_name;
        chip.addEventListener("click", () => selectPatternsMedFilter(bm.med_id));
        chips.append(chip);
      }
      promptBox.append(lbl, chips);
      box.append(promptBox);
    }
    return;
  }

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

function shortSpanDate(iso) {
  if (!iso || iso.length < 10) return iso || "";
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function populateRecordChangeForm() {
  const medSel = $("rc-med-select");
  if (!medSel) return;
  const prevVal = medSel.value;
  medSel.replaceChildren();
  const meds = state.medications || [];
  for (const m of meds) {
    const opt = document.createElement("option");
    opt.value = m.id;
    opt.textContent = medDisplayName(m) + (Number(m.active) === 1 ? "" : " (paused)");
    medSel.append(opt);
  }
  if (!meds.length) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "Add a medication in Customize first";
    medSel.append(opt);
  } else if (prevVal && meds.some((m) => m.id === prevVal)) {
    medSel.value = prevVal;
  }
  const dateEl = $("rc-date");
  if (dateEl && !dateEl.value) {
    dateEl.value = localDateIso();
  }
  if (dateEl) dateEl.max = localDateIso();
  const typeEl = $("rc-change-type");
  const doseField = $("rc-dose-field");
  if (typeEl && doseField) {
    doseField.hidden = typeEl.value === "paused";
  }
}

function renderTitrationSection(analytics) {
  const titrations = Array.isArray(analytics?.titration_comparisons)
    ? analytics.titration_comparisons
    : [];
  const doseEras = Array.isArray(analytics?.med_comparison?.dose_eras)
    ? analytics.med_comparison.dose_eras
    : [];
  const eraCountByMed = new Map();
  for (const era of doseEras) {
    const k = String(era.med_id || era.med_base_name || "").toLowerCase();
    eraCountByMed.set(k, (eraCountByMed.get(k) || 0) + 1);
  }
  const hasMultiEra = [...eraCountByMed.values()].some((cnt) => cnt >= 2);
  const hasDoseChangeMs = titrations.some((t) => t.change_type === "dose_changed");

  // Milestone chip bar inside Trend card
  const chipBar = $("titration-milestone-chips");
  if (chipBar) {
    chipBar.replaceChildren();
    chipBar.hidden = titrations.length === 0;
    if (titrations.length > 0) {
      if (!state.activeMilestoneId || !titrations.some((t) => t.id === state.activeMilestoneId)) {
        state.activeMilestoneId = titrations[titrations.length - 1].id;
      }
      for (const ms of titrations) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "tb-chip num";
        b.setAttribute("aria-pressed", String(ms.id === state.activeMilestoneId));
        const sp = document.createElement("span");
        sp.textContent = `${shortSpanDate(ms.effective_date)} · ${ms.short_tag || ms.med_name}`;
        b.append(sp);
        b.addEventListener("click", () => {
          state.activeMilestoneId = ms.id;
          renderPatternsTab();
        });
        chipBar.append(b);
      }
    } else {
      state.activeMilestoneId = "";
    }
  }

  const card = $("titration-compare-card");
  if (!card) return;

  const showCard = titrations.length > 0 || hasMultiEra;
  card.hidden = !showCard;
  if (!showCard) return;

  const activeMs = titrations.find((t) => t.id === state.activeMilestoneId) || titrations[0] || null;
  const headingEl = $("titration-compare-heading");
  const subEl = $("titration-compare-sub");
  const baGrid = $("titration-ba-grid");
  const spanSeg = $("titration-span-seg");
  const delBtn = $("delete-milestone-btn");

  if (spanSeg) {
    spanSeg.hidden = !activeMs;
    for (const btn of /** @type {NodeListOf<HTMLElement>} */ (spanSeg.querySelectorAll("[data-titration-span]"))) {
      btn.setAttribute("aria-pressed", String(Number(btn.dataset.titrationSpan) === state.titrationSpan));
    }
  }
  if (delBtn) delBtn.hidden = !activeMs;

  baGrid.replaceChildren();
  if (activeMs) {
    const winKey = String(state.titrationSpan === 7 ? 7 : 14);
    const comp = activeMs.windows?.[winKey] || activeMs.windows?.["14"] || null;
    if (headingEl) headingEl.textContent = `Before vs. After · ${activeMs.title}`;
    if (subEl && comp) {
      const b = comp.before;
      const a = comp.after;
      const noteSuffix = activeMs.note ? ` · ${activeMs.note}` : "";
      subEl.textContent =
        `${shortSpanDate(b.start_date)}–${shortSpanDate(b.end_date)} (${b.logged_days}d logged) vs. ` +
        `${shortSpanDate(a.start_date)}–${shortSpanDate(a.end_date)} (${a.logged_days}d logged)${noteSuffix}`;
    }

    if (comp) {
      const b = comp.before;
      const a = comp.after;
      const d = comp.deltas || {};

      const activeFacetSlots = FACET_SLOTS.filter((s) => facetSpec(s).enabled !== false);
      const metricSlots = (activeFacetSlots.length ? activeFacetSlots : ["focus", "mood"]).slice(0, 2);

      const cells = [];
      for (const slot of metricSlots) {
        const sp = facetSpec(slot);
        const dv = d[slot];
        let deltaText = "—";
        let tone = "flat";
        if (dv != null && Number.isFinite(Number(dv))) {
          deltaText = fmtDelta(dv);
          if (dv >= 0.1) tone = "pos";
          else if (dv <= -0.1) tone = "neg";
        }
        cells.push({
          label: `${sp.label} avg (1–3)`,
          before: fmtScore(b[slot]),
          after: fmtScore(a[slot]),
          delta: deltaText,
          tone,
        });
      }

      // Wear-off / crash entries (fewer drops = positive!)
      const bDrops = Number(b.drop_entries || 0);
      const aDrops = Number(a.drop_entries || 0);
      let dropDeltaTxt = "0";
      let dropTone = "flat";
      if (d.drop_pct_change != null) {
        const pct = Number(d.drop_pct_change);
        dropDeltaTxt = pct === 0 ? "0%" : `${pct > 0 ? "+" : "−"}${Math.abs(pct)}%`;
        dropTone = pct < 0 ? "pos" : pct > 0 ? "neg" : "flat";
      } else if (aDrops !== bDrops) {
        const diff = aDrops - bDrops;
        dropDeltaTxt = `${diff > 0 ? "+" : "−"}${Math.abs(diff)}`;
        dropTone = diff < 0 ? "pos" : "neg";
      }
      cells.push({
        label: "Wear-off / crash entries",
        before: String(bDrops),
        after: String(aDrops),
        delta: dropDeltaTxt,
        tone: dropTone,
      });

      // Avg dose -> drop duration (longer duration = positive!)
      const bDur = b.avg_hours_to_drop;
      const aDur = a.avg_hours_to_drop;
      let durDeltaTxt = "—";
      let durTone = "flat";
      if (d.avg_hours_to_drop != null && Number.isFinite(Number(d.avg_hours_to_drop))) {
        const dd = Number(d.avg_hours_to_drop);
        durDeltaTxt = `${dd > 0 ? "+" : dd < 0 ? "−" : ""}${Math.abs(dd).toFixed(1)}h`;
        durTone = dd >= 0.3 ? "pos" : dd <= -0.3 ? "neg" : "flat";
      }
      cells.push({
        label: "Avg dose → drop",
        before: bDur != null ? `${Number(bDur).toFixed(1)}h` : "—",
        after: aDur != null ? `${Number(aDur).toFixed(1)}h` : "—",
        delta: durDeltaTxt,
        tone: durTone,
      });

      for (const c of cells) {
        const cell = document.createElement("div");
        cell.className = "ba-cell";
        const lbl = document.createElement("span");
        lbl.className = "ba-label";
        lbl.textContent = c.label;
        const vals = document.createElement("div");
        vals.className = "ba-vals num";
        const prev = document.createElement("span");
        prev.className = "ba-prev";
        prev.textContent = c.before;
        const arr = makeUiIcon("arrow-right", "ui-icon-sm");
        arr.classList.add("muted");
        const next = document.createElement("span");
        next.textContent = c.after;
        vals.append(prev, arr, next);
        const deltaEl = document.createElement("span");
        deltaEl.className = `tb-delta num ${c.tone === "pos" ? "tb-delta-pos" : c.tone === "neg" ? "tb-delta-neg" : "tb-delta-flat"}`;
        deltaEl.textContent = c.delta;
        cell.append(lbl, vals, deltaEl);
        baGrid.append(cell);
      }
    }
  } else {
    if (headingEl) headingEl.textContent = "Dose-Era History";
    if (subEl) subEl.textContent = "Historical entries preserve the medication dose logged at the time.";
  }

  // Dose-Era Breakdown list
  const eraWrap = $("titration-era-wrap");
  const eraList = $("titration-era-list");
  if (eraWrap && eraList) {
    eraList.replaceChildren();
    const showEras = doseEras.length > 0 && (hasMultiEra || hasDoseChangeMs);
    eraWrap.hidden = !showEras;
    if (showEras) {
      const enabledSlots = FACET_SLOTS.filter((s) => facetSpec(s).enabled !== false);
      const slotsToShow = enabledSlots.length ? enabledSlots : FACET_SLOTS;
      for (const era of doseEras) {
        const row = document.createElement("div");
        row.className = `era-row${era.is_current ? " is-current" : ""}`;

        const left = document.createElement("div");
        left.className = "era-row-main";
        const titleLine = document.createElement("div");
        titleLine.className = "era-row-title";
        const st = document.createElement("strong");
        st.textContent = era.era_label;
        const badge = document.createElement("span");
        badge.className = era.is_current ? "badge badge-accent num" : "badge num";
        const spanTxt =
          era.first_date === era.last_date
            ? shortSpanDate(era.first_date)
            : `${shortSpanDate(era.first_date)}–${shortSpanDate(era.last_date)}`;
        badge.textContent = `${era.is_current ? "Current" : "Prior"} · ${spanTxt}`;
        titleLine.append(st, badge);

        const metaBits = [`Taken ${era.days_taken}d`];
        if (era.drop_count > 0) {
          metaBits.push(`${era.drop_count} wear-off/crash`);
        }
        if (era.avg_hours_to_drop != null) {
          metaBits.push(`~${Number(era.avg_hours_to_drop).toFixed(1)}h duration`);
        }
        const meta = document.createElement("div");
        meta.className = "muted tiny num";
        meta.textContent = metaBits.join(" · ");
        left.append(titleLine, meta);

        const right = document.createElement("div");
        right.className = era.is_current ? "era-row-metrics num" : "era-row-metrics num muted";
        right.textContent = slotsToShow
          .map((slot) => `${facetSpec(slot).label} ${fmtScore(era[slot])}`)
          .join(" · ");

        row.append(left, right);
        eraList.append(row);
      }
    }
  }
}

export function renderPatternsTab() {
  const analytics = state.dashboard?.analytics;
  if (!analytics) return;

  renderPatternsMedFilterControls(analytics);
  const activeMedFilter = analytics.active_med_filter || null;

  const fSpec = facetSpec("focus");
  const mSpec = facetSpec("mood");
  const eSpec = facetSpec("energy");
  const fLbl = fSpec.label;
  const mLbl = mSpec.label;
  const eLbl = eSpec.label;
  const fShort = fLbl.slice(0, 1).toUpperCase();
  const mShort = mLbl.slice(0, 1).toUpperCase();
  const eShort = eLbl.slice(0, 1).toUpperCase();

  $("med-window-sub").textContent = activeMedFilter
    ? `Last ${state.windowDays} days · ${activeMedFilter.name}`
    : `Last ${state.windowDays} days`;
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

  const toggleChangeBtn = $("toggle-med-change-btn");
  if (toggleChangeBtn) {
    toggleChangeBtn.hidden = !showMedsSection;
  }
  populateRecordChangeForm();

  if (showMedsSection) {
    renderMedComparison(analytics.med_comparison, analytics.series, activeMedFilter);
    renderCrashFingerprint(analytics.crash_fingerprint);
    renderPostDoseChart($("post-dose-chart-wrap"), analytics.post_dose_curve, {
      showEnergy: state.showEnergySeries,
      onSelectCrash: () => actions.drillDownTimelineFromPatterns({ crash: true }),
      facetLabels: state.facetConfig?.facets,
    });
  }

  renderTitrationSection(analytics);

  populateTrendOverlaySelect(analytics.experiments);
  const overlayExp = state.overlayExperimentId
    ? (analytics.experiments || []).find((e) => e.id === state.overlayExperimentId) || null
    : null;
  const titrations = Array.isArray(analytics.titration_comparisons)
    ? analytics.titration_comparisons
    : [];
  renderTrendChart($("trend-chart-wrap"), analytics.series, state.windowDays, {
    showEnergy: state.showEnergySeries,
    onSelectDate: (iso) => actions.jumpToDateOnLog(iso),
    overlayExperiment: overlayExp,
    facetLabels: state.facetConfig?.facets,
    milestones: titrations,
    activeMilestoneId: state.activeMilestoneId,
    compareSpan: state.titrationSpan,
    onSelectMilestone: (msId) => {
      state.activeMilestoneId = msId;
      renderPatternsTab();
    },
  });

  const todBox = $("tod-body");
  todBox.replaceChildren();
  const tod = analytics.time_of_day || {};
  const hasTod = ["morning", "afternoon", "evening"].some((k) => (tod[k]?.count || 0) > 0);
  if (!hasTod) {
    const p = document.createElement("p");
    p.className = "muted small-note";
    p.textContent = "No entries in this timeframe.";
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
    p.textContent = "Not enough tagged days yet.";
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

function syncFlowsheetQuestionsPrint() {
  const ta = $("flowsheet-visit-questions");
  const printEl = $("flowsheet-visit-questions-print");
  const box = $("fs-questions-box");
  const text = (ta ? ta.value : state.flowsheetQuestions || "").trim();
  state.flowsheetQuestions = ta ? ta.value : state.flowsheetQuestions;
  if (printEl) {
    printEl.replaceChildren();
    if (text) {
      const ul = document.createElement("ul");
      ul.className = "fs-compact-list";
      for (const rawLine of text.split(/\r?\n/)) {
        const cleaned = rawLine.replace(/^\s*[-•*]\s*/, "").trim();
        if (!cleaned) continue;
        const li = document.createElement("li");
        li.textContent = cleaned;
        ul.append(li);
      }
      printEl.append(ul);
    } else {
      const p = document.createElement("p");
      p.className = "muted tiny";
      p.textContent = "No visit questions entered.";
      printEl.append(p);
    }
  }
  if (box) {
    box.classList.toggle("is-empty-questions", !text);
  }
}

function renderFlowsheetReadout(detail, facets, dropFlags = null) {
  const readout = $("fs-sm-readout");
  if (!readout) return;
  readout.replaceChildren();
  const left = document.createElement("span");
  if (detail?.point) {
    const pt = detail.point;
    const st = document.createElement("strong");
    const msTxt = detail.milestone ? ` (${detail.milestone.short_tag || detail.milestone.title})` : "";
    st.textContent = `${shortSpanDate(pt.date)}${msTxt}: `;
    const bits = [];
    if (facets.focus?.enabled !== false && pt.focus != null) {
      bits.push(`${facets.focus.label} ${fmtScore(pt.focus)}`);
    }
    if (facets.mood?.enabled !== false && pt.mood != null) {
      bits.push(`${facets.mood.label} ${fmtScore(pt.mood)}`);
    }
    if (facets.energy?.enabled !== false && pt.energy != null) {
      bits.push(`${facets.energy.label} ${fmtScore(pt.energy)}`);
    }
    for (const rs of (detail.railStatuses || []).slice(0, 3)) {
      if (rs.status && rs.status !== "—") bits.push(`${rs.label}: ${rs.status}`);
    }
    if (pt.has_crash) bits.push("Crash");
    else if (pt.has_wear_off) bits.push("Wearing off");
    left.append(st, document.createTextNode(bits.join(" · ") || "No entries logged"));
  } else {
    left.textContent = "Select any day column to inspect.";
  }

  const legend = document.createElement("span");
  legend.className = "fs-sm-key";
  const keyBits = [];
  if (facets.focus?.enabled !== false) keyBits.push(["swatch-focus", facets.focus.label]);
  if (facets.mood?.enabled !== false) keyBits.push(["swatch-mood", facets.mood.label]);
  if (facets.energy?.enabled !== false) keyBits.push(["swatch-energy", facets.energy.label]);
  const showWear = dropFlags ? Boolean(dropFlags.hasWearOff) : true;
  const showCrash = dropFlags ? Boolean(dropFlags.hasCrash) : true;
  if (showWear) keyBits.push(["swatch-wearoff", "Wear-off"]);
  if (showCrash) keyBits.push(["swatch-crash", "Crash"]);
  for (const [cls, text] of keyBits) {
    const item = document.createElement("span");
    item.className = "legend-item";
    const sw = document.createElement("span");
    sw.className = `legend-swatch ${cls}`;
    item.append(sw, document.createTextNode(text));
    legend.append(item);
  }
  readout.append(left, legend);
}

function renderClinicalFlowsheet(data) {
  const analytics = data?.analytics || {};
  const facets = analytics.facets || state.facetConfig?.facets || {};
  const fSpec = facets.focus || facetSpec("focus");
  const mSpec = facets.mood || facetSpec("mood");
  const eSpec = facets.energy || facetSpec("energy");
  const fOn = fSpec.enabled !== false;
  const mOn = mSpec.enabled !== false;
  const eOn = eSpec.enabled !== false;

  const series = Array.isArray(analytics.series) ? analytics.series : [];
  const cov = analytics.coverage || {};
  const avg = analytics.averages_window || {};
  const mc = analytics.med_comparison || {};
  const titrations = Array.isArray(analytics.titration_comparisons)
    ? analytics.titration_comparisons
    : [];
  const meds = Array.isArray(data.medications) ? data.medications : [];
  const activeMeds = meds.filter((m) => Number(m.active) === 1);
  const hasMeds = Boolean(
    activeMeds.length > 0 ||
      (mc.by_medication?.length || 0) > 0 ||
      (mc.med?.days || 0) > 0,
  );

  // Zone 1: Header Band
  const titleEl = $("fs-title");
  if (titleEl) {
    const titleFacets = [
      fOn ? fSpec.label : "",
      mOn ? mSpec.label : "",
      eOn ? eSpec.label : "",
    ].filter(Boolean);
    titleEl.textContent = hasMeds
      ? `${titleFacets.join(", ") || "Focus"} & Medication Flowsheet`
      : `${titleFacets.join(", ") || "Focus"} Flowsheet`;
  }

  const startIso = series[0]?.date || "";
  const endIso = series[series.length - 1]?.date || data.today || "";
  const spanLabel = startIso && endIso ? `${shortSpanDate(startIso)} – ${shortSpanDate(endIso)}` : `Last ${data.window_days || state.windowDays}d`;
  const scaleParts = [];
  for (const slot of FACET_SLOTS) {
    const sp = facets[slot] || facetSpec(slot);
    if (sp.enabled !== false) {
      scaleParts.push(`${sp.label} 1=${sp.options?.["1"] || "Low"}/2=${sp.options?.["2"] || "Mid"}/3=${sp.options?.["3"] || "High"}`);
    }
  }
  const covEl = $("fs-coverage");
  if (covEl) {
    covEl.textContent =
      `${spanLabel} (${data.window_days || state.windowDays} days) · ` +
      `${cov.logged_window || 0}/${data.window_days || state.windowDays} days logged · ` +
      `${cov.total_pulses_window || 0} timestamped entries · Scale ${scaleParts.join("; ")}`;
  }

  const regimenRow = $("fs-regimen-row");
  if (regimenRow) {
    regimenRow.replaceChildren();
    regimenRow.hidden = !hasMeds;
    if (hasMeds) {
      const latestChangeByMed = new Map();
      for (const tc of titrations) {
        const key = tc.med_id || String(tc.med_name || "").toLowerCase();
        if (key) latestChangeByMed.set(key, tc);
      }
      for (const m of activeMeds) {
        const chip = document.createElement("span");
        chip.className = m.med_type === "stimulant" ? "badge badge-accent" : "badge";
        const typeTxt = MED_TYPE_TEXT[m.med_type] || "";
        const ch = latestChangeByMed.get(m.id) || latestChangeByMed.get(String(m.name || "").toLowerCase());
        let chSuffix = "";
        if (ch) {
          if (ch.change_type === "dose_changed" && ch.prev_dose) {
            chSuffix = ` (from ${ch.prev_dose} ${shortSpanDate(ch.effective_date)})`;
          } else if (ch.change_type === "started") {
            chSuffix = ` (started ${shortSpanDate(ch.effective_date)})`;
          }
        }
        chip.textContent = [medDisplayName(m), typeTxt].filter(Boolean).join(" · ") + chSuffix;
        regimenRow.append(chip);
      }
      if (!activeMeds.length && data.profile?.med_name) {
        const chip = document.createElement("span");
        chip.className = "badge badge-accent";
        chip.textContent = `${data.profile.med_name} ${data.profile.med_typical_dose || ""}`.trim();
        regimenRow.append(chip);
      }
    }
  }

  const avgPill = $("fs-avg-pill");
  if (avgPill) {
    const avgBits = [];
    if (fOn) avgBits.push(`${fSpec.label} ${fmtScore(avg.focus)}`);
    if (mOn) avgBits.push(`${mSpec.label} ${fmtScore(avg.mood)}`);
    if (eOn) avgBits.push(`${eSpec.label} ${fmtScore(avg.energy)}`);
    avgPill.textContent = `Avg: ${avgBits.join(" · ")}`;
  }

  const mwBox = $("fs-mood-watch");
  if (mwBox) {
    const mw = data.mood_watch || analytics.mood_watch;
    mwBox.hidden = !mw?.active;
    if (mw?.active) mwBox.textContent = mw.message || "";
  }

  // Zone 2: Synchronized Small-Multiples SVG
  const smWrap = $("fs-sm-wrap");
  if (smWrap) {
    const smDropFlags = {
      hasCrash: series.some((pt) => Boolean(pt.has_crash)),
      hasWearOff: series.some((pt) => Boolean(pt.has_wear_off && !pt.has_crash)),
    };
    const defaultDay = renderClinicalSmallMultiples(smWrap, {
      series,
      byMedication: mc.by_medication || [],
      experiments: analytics.experiments || [],
      milestones: titrations,
      facetLabels: facets,
      onSelectDay: (detail) => renderFlowsheetReadout(detail, facets, smDropFlags),
    });
    renderFlowsheetReadout(defaultDay, facets, smDropFlags);
  }

  // Zone 3 Left: Compact Post-Dose Curve OR Within-Day Timing (unmedicated fallback)
  const pdcHeading = $("fs-pdc-heading");
  const pdcBadge = $("fs-pdc-badge");
  const pdcWrap = $("fs-pdc-chart-wrap");
  const pdcCap = $("fs-pdc-caption");
  const pdc = analytics.post_dose_curve || {};
  const cfp = analytics.crash_fingerprint || {};
  const plottedPdc = hasMeds && pdcWrap ? renderCompactPostDoseChart(pdcWrap, pdc, { facetLabels: facets }) : false;

  if (plottedPdc) {
    if (pdcHeading) pdcHeading.textContent = "2 · Post-Dose Curve (0–10h+)";
    if (pdcBadge) {
      const badgeBits = [];
      if (cfp.typical_post_dose_window) badgeBits.push(cfp.typical_post_dose_window);
      if (cfp.typical_clock_window) badgeBits.push(`(${cfp.typical_clock_window})`);
      pdcBadge.hidden = badgeBits.length === 0;
      if (badgeBits.length) pdcBadge.textContent = `Drops: ${badgeBits.join(" ")}`;
    }
    if (pdcCap) {
      const capParts = [];
      if (pdc.peak_focus_window) capParts.push(`Peak ${fSpec.label.toLowerCase()} ${pdc.peak_focus_window}.`);
      if (cfp.has_signal && cfp.summary) capParts.push(cfp.summary);
      pdcCap.textContent = capParts.join(" ") || "Averaged across timestamped check-ins after dose.";
    }
  } else {
    if (pdcHeading) pdcHeading.textContent = "2 · Within-Day Timing";
    if (pdcBadge) pdcBadge.hidden = true;
    if (pdcWrap) {
      pdcWrap.replaceChildren();
      const tod = analytics.time_of_day || {};
      const list = document.createElement("div");
      list.className = "stack-xs";
      let anyTod = false;
      for (const [key, label] of [
        ["morning", "Morning"],
        ["afternoon", "Afternoon"],
        ["evening", "Evening"],
      ]) {
        const b = tod[key];
        if (!b || !b.count) continue;
        anyTod = true;
        const r = document.createElement("div");
        r.className = "signal-row";
        const l = document.createElement("span");
        l.textContent = `${label} (${b.count})`;
        const v = document.createElement("span");
        v.className = "muted num";
        const bits = [];
        if (fOn) bits.push(`${fSpec.label} ${fmtScore(b.focus)}`);
        if (mOn) bits.push(`${mSpec.label} ${fmtScore(b.mood)}`);
        if (eOn) bits.push(`${eSpec.label} ${fmtScore(b.energy)}`);
        v.textContent = bits.join(" · ");
        r.append(l, v);
        list.append(r);
      }
      if (!anyTod) {
        const p = document.createElement("p");
        p.className = "muted tiny";
        p.textContent = "No timestamped check-ins in this window.";
        list.append(p);
      }
      pdcWrap.append(list);
    }
    if (pdcCap) {
      pdcCap.textContent = hasMeds
        ? "Log a dose plus follow-up check-ins to populate the post-dose curve."
        : "Average ratings grouped by local time of day.";
    }
  }

  // Zone 3 Right: Semantic Comparison Table (.tb-table-wrapper.stackable)
  const headRow = $("fs-table-head-row");
  const tbody = $("fs-table-body");
  const captionEl = $("fs-table-caption");
  const effectsLine = $("fs-effects-line");
  if (captionEl) {
    captionEl.textContent = hasMeds ? "3 · Regimen & Co-Factor Comparison" : "3 · Context Factor Comparison";
  }

  const activeFacetCols = FACET_SLOTS.filter((slot) => (facets[slot] || facetSpec(slot)).enabled !== false);
  const facetCols = activeFacetCols.length ? activeFacetCols : ["focus", "mood"];
  const facetColLabels = facetCols.map((slot) => (facets[slot] || facetSpec(slot)).label);

  if (headRow) {
    headRow.replaceChildren();
    const cols = hasMeds
      ? ["Condition", "Days", ...facetColLabels, "Drops"]
      : ["Condition", "Days", ...facetColLabels];
    cols.forEach((cLabel, i) => {
      const th = document.createElement("th");
      th.scope = "col";
      if (i > 0) th.className = "num";
      th.textContent = cLabel;
      headRow.append(th);
    });
  }

  if (tbody) {
    tbody.replaceChildren();
    const rows = [];
    if (hasMeds) {
      const doseEras = Array.isArray(mc.dose_eras) ? mc.dose_eras : [];
      const eraCounts = new Map();
      for (const er of doseEras) {
        const k = String(er.med_id || er.med_base_name || "").toLowerCase();
        eraCounts.set(k, (eraCounts.get(k) || 0) + 1);
      }
      const useEras = [...eraCounts.values()].some((n) => n >= 2);

      if (useEras) {
        for (const era of doseEras.slice(0, 4)) {
          rows.push([
            `${era.era_label} (${era.is_current ? "current" : "prior"})`,
            `${era.days_taken}d`,
            ...facetCols.map((slot) => fmtScore(era[slot])),
            String(era.drop_count || 0),
          ]);
        }
      } else {
        for (const bm of (mc.by_medication || []).slice(0, 4)) {
          rows.push([
            bm.med_name,
            `${bm.days_taken ?? bm.days}d`,
            ...facetCols.map((slot) => fmtScore(bm[slot])),
            String((bm.wearing_off_count || 0) + (bm.crash_count || 0)),
          ]);
        }
      }
      if ((mc.no_med?.days || 0) > 0) {
        rows.push([
          "No-med days",
          `${mc.no_med.days}d`,
          ...facetCols.map((slot) => fmtScore(mc.no_med[slot])),
          "—",
        ]);
      }
      if ((mc.med_protein_split?.with_protein?.days || 0) >= 2) {
        const wp = mc.med_protein_split.with_protein;
        rows.push([
          "Med + protein",
          `${wp.days}d`,
          ...facetCols.map((slot) => fmtScore(wp[slot])),
          "—",
        ]);
      }
      if ((mc.med_caffeine_split?.with_caffeine?.days || 0) >= 2) {
        const wc = mc.med_caffeine_split.with_caffeine;
        rows.push([
          "Med + caffeine",
          `${wc.days}d`,
          ...facetCols.map((slot) => fmtScore(wc[slot])),
          "—",
        ]);
      }
    } else {
      for (const sig of (analytics.context_signals || []).slice(0, 5)) {
        rows.push([
          sig.label,
          `${sig.days_with}d`,
          ...facetCols.map((slot) => fmtScore(sig[`${slot}_with`])),
        ]);
      }
    }

    const totalCols = (hasMeds ? 3 : 2) + facetCols.length;
    if (!rows.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = totalCols;
      td.className = "muted";
      td.textContent = "Not enough comparison days logged yet.";
      tr.append(td);
      tbody.append(tr);
    } else {
      const colLabels = hasMeds
        ? ["Days", ...facetColLabels, "Drops"]
        : ["Days", ...facetColLabels];
      for (const rVals of rows) {
        const tr = document.createElement("tr");
        const th = document.createElement("th");
        th.scope = "row";
        th.textContent = rVals[0];
        tr.append(th);
        rVals.slice(1).forEach((val, idx) => {
          const td = document.createElement("td");
          td.className = "num";
          td.dataset.label = colLabels[idx] || "";
          td.textContent = val;
          tr.append(td);
        });
        tbody.append(tr);
      }
    }
  }

  if (effectsLine) {
    const tags = mc.top_feel_tags || [];
    effectsLine.hidden = !hasMeds || tags.length === 0;
    if (hasMeds && tags.length > 0) {
      effectsLine.replaceChildren();
      const st = document.createElement("strong");
      st.textContent = "Reported med effects: ";
      effectsLine.append(
        st,
        document.createTextNode(tags.map((t) => `${t.label} (${t.count}×)`).join(" · ")),
      );
    }
  }

  // Zone 4: Habits & Recent Context + Privacy Switch
  const habitsList = $("fs-habits-list");
  if (habitsList) {
    habitsList.replaceChildren();
    const exps = analytics.experiments || [];
    const kept = exps.filter((e) => e.status === "playbook" || e.status === "shelved");
    const active = exps.filter((e) => e.status === "active");
    for (const e of kept.slice(0, 4)) {
      const li = document.createElement("li");
      const st = document.createElement("strong");
      st.textContent = e.status === "playbook" ? "Kept habit: " : "Paused: ";
      const extra = e.verdict_note ? ` — ${e.verdict_note}` : "";
      li.append(st, document.createTextNode(`${e.title} (${e.total_done}d done)${extra}`));
      habitsList.append(li);
    }
    for (const e of active.slice(0, 2)) {
      const li = document.createElement("li");
      const st = document.createElement("strong");
      st.textContent = `Active trial (Day ${e.elapsed_days}/${e.target_days}): `;
      li.append(st, document.createTextNode(`${e.title} (${e.cycle_done} done)`));
      habitsList.append(li);
    }
    if (!habitsList.childElementCount) {
      const li = document.createElement("li");
      li.className = "muted";
      li.textContent = "No active experiments or kept habits yet.";
      habitsList.append(li);
    }
  }

  const notesToggle = $("flowsheet-include-notes-toggle");
  if (notesToggle) notesToggle.checked = Boolean(state.flowsheetIncludeNotes);
  const notesBlock = $("fs-notes-block");
  const profNotesEl = $("fs-profile-notes");
  const notesHeading = $("fs-notes-heading");
  const notesList = $("fs-notes-list");
  const profNotes = String(data.profile?.notes || "").trim();
  const recentNotes = Array.isArray(data.recent_notes) ? data.recent_notes : [];

  if (profNotesEl) {
    profNotesEl.hidden = !profNotes;
    if (profNotes) {
      profNotesEl.replaceChildren();
      const st = document.createElement("strong");
      st.textContent = "Context: ";
      profNotesEl.append(st, document.createTextNode(profNotes));
    }
  }
  if (notesList) {
    notesList.replaceChildren();
    for (const rn of recentNotes.slice(0, 6)) {
      const li = document.createElement("li");
      li.className = "num";
      const code = document.createElement("code");
      const tm = rn.time_label ? ` ${formatClock(rn.time_label)}` : "";
      code.textContent = `${shortSpanDate(rn.local_date)}${tm}`;
      const bodyTxt = [rn.activity ? `[${rn.activity}]` : "", rn.note].filter(Boolean).join(" ");
      li.append(code, document.createTextNode(` — ${bodyTxt}`));
      notesList.append(li);
    }
  }
  if (notesHeading) notesHeading.hidden = recentNotes.length === 0;
  if (notesBlock) {
    notesBlock.hidden = !state.flowsheetIncludeNotes || (!profNotes && recentNotes.length === 0);
  }

  // Zone 5: Editable Visit Questions (preserved in session state across window changes)
  const qInput = $("flowsheet-visit-questions");
  if (qInput && qInput.value !== state.flowsheetQuestions) {
    qInput.value = state.flowsheetQuestions;
  }
  syncFlowsheetQuestionsPrint();
}

export async function loadDoctorSummary() {
  const target = $("summary-rendered");
  const covEl = $("fs-coverage");
  if (covEl) covEl.textContent = "Building clinical flowsheet…";
  try {
    const data = await apiJson(
      `/api/summary/prescriber?today=${encodeURIComponent(localDateIso())}&window_days=${state.windowDays}`,
    );
    state.flowsheetData = data;
    state.summaryMarkdown = data.markdown || "";
    if (target) renderMarkdown(target, state.summaryMarkdown);
    renderClinicalFlowsheet(data);
  } catch (err) {
    if (covEl) covEl.textContent = err.message || "Could not load prescriber summary.";
  }
}

export function wirePatternsEvents() {
  $("patterns-med-select")?.addEventListener("change", (e) => {
    selectPatternsMedFilter(e.target.value);
  });
  $("chart-energy-toggle").addEventListener("click", () => {
    state.showEnergySeries = !state.showEnergySeries;
    renderPatternsTab();
  });
  $("chart-exp-overlay-select").addEventListener("change", (e) => {
    state.overlayExperimentId = e.target.value;
    renderPatternsTab();
  });

  // FOCUS-2: Titration Log inline form & ±7d / ±14d toggle
  const toggleBtn = $("toggle-med-change-btn");
  const rcForm = $("record-med-change-form");
  toggleBtn?.addEventListener("click", () => {
    if (!rcForm) return;
    const nextOpen = rcForm.hidden;
    rcForm.hidden = !nextOpen;
    toggleBtn.setAttribute("aria-expanded", String(nextOpen));
    if (nextOpen) populateRecordChangeForm();
  });
  $("rc-cancel-btn")?.addEventListener("click", () => {
    if (rcForm) rcForm.hidden = true;
    toggleBtn?.setAttribute("aria-expanded", "false");
  });
  $("rc-change-type")?.addEventListener("change", (e) => {
    const doseField = $("rc-dose-field");
    if (doseField) doseField.hidden = e.target.value === "paused";
  });
  rcForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const medId = $("rc-med-select")?.value || "";
    const medObj = (state.medications || []).find((m) => m.id === medId);
    if (!medObj) {
      showToast("Add a medication in Customize first.", { tone: "warm" });
      return;
    }
    const changeType = $("rc-change-type")?.value || "dose_changed";
    const nextDose = $("rc-dose")?.value.trim() || "";
    const effDate = $("rc-date")?.value || localDateIso();
    const note = $("rc-note")?.value.trim() || "";
    const applyToMed = Boolean($("rc-apply-med")?.checked);
    const submitBtn = $("rc-submit-btn");
    if (submitBtn) submitBtn.disabled = true;
    try {
      const res = await apiJson("/api/medication-changes", {
        method: "POST",
        body: JSON.stringify({
          med_id: medObj.id,
          med_name: medObj.name,
          change_type: changeType,
          prev_dose: medObj.dose || "",
          next_dose: changeType === "paused" ? "" : nextDose,
          effective_date: effDate,
          note,
          apply_to_medication: applyToMed,
        }),
      });
      if (res.medication_change?.id) {
        state.activeMilestoneId = res.medication_change.id;
      }
      rcForm.reset();
      rcForm.hidden = true;
      toggleBtn?.setAttribute("aria-expanded", "false");
      showToast("Saved regimen milestone", { tone: "ok" });
      await actions.loadDashboard();
    } catch (err) {
      showToast(err.message || "Could not save milestone", { tone: "danger" });
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  });

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-titration-span]"))) {
    btn.addEventListener("click", () => {
      state.titrationSpan = Number(btn.dataset.titrationSpan) === 7 ? 7 : 14;
      renderPatternsTab();
    });
  }

  $("delete-milestone-btn")?.addEventListener("click", async () => {
    const msId = state.activeMilestoneId;
    if (!msId) return;
    const ok = await confirmAction({
      title: "Remove titration milestone?",
      body: "This removes the timeline pin without altering your logged entries or current medication.",
      confirmLabel: "Remove",
      danger: true,
    });
    if (!ok) return;
    try {
      await apiJson(`/api/medication-changes/${encodeURIComponent(msId)}`, { method: "DELETE" });
      state.activeMilestoneId = "";
      showToast("Milestone removed", { tone: "warm" });
      await actions.loadDashboard();
    } catch (err) {
      showToast(err.message || "Could not remove milestone", { tone: "danger" });
    }
  });

  // FOCUS-3: Prescriber Sheet entry & Flowsheet controls
  $("patterns-prescriber-btn")?.addEventListener("click", () => actions.openDoctorFrom("patterns"));
  $("mood-watch-summary-btn").addEventListener("click", () => actions.openDoctorFrom("patterns"));

  $("flowsheet-include-notes-toggle")?.addEventListener("change", (e) => {
    state.flowsheetIncludeNotes = Boolean(e.target.checked);
    const notesBlock = $("fs-notes-block");
    if (notesBlock) {
      const hasAnyNotes = Boolean(
        String(state.flowsheetData?.profile?.notes || "").trim() ||
          (state.flowsheetData?.recent_notes?.length || 0) > 0,
      );
      notesBlock.hidden = !state.flowsheetIncludeNotes || !hasAnyNotes;
    }
  });

  $("flowsheet-visit-questions")?.addEventListener("input", syncFlowsheetQuestionsPrint);

  $("mood-watch-ask-btn").addEventListener("click", () => actions.openAdvisorWithPrompt(buildMoodWatchPrompt()));
  $("med-compare-ask-btn").addEventListener("click", () => actions.openAdvisorWithPrompt(buildMedComparePrompt()));
  $("post-dose-ask-btn").addEventListener("click", () => actions.openAdvisorWithPrompt(buildPostDosePrompt()));
  $("signals-ask-btn").addEventListener("click", () => actions.openAdvisorWithPrompt(buildTagSignalsPrompt()));

  $("doctor-draft-questions-btn").addEventListener("click", () =>
    actions.openAdvisorWithPrompt(buildPrescriberQuestionsPrompt()),
  );
  $("print-summary-btn").addEventListener("click", () => {
    syncFlowsheetQuestionsPrint();
    printSection("#clinical-flowsheet", { title: "Focus Lab — Clinical Flowsheet" });
  });
}
