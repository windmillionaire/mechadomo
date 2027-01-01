/* Decisions — Shared Scoring, Standings, Gut-Check Widgets & Deep Step 4 */

import { ariaNotify, showToast, tbIcon } from "toolbox-ui";
import { api, generateScoresForDecision, setCurrentBundle } from "../api.js";
import {
  $,
  makeDisclosureSummary,
  makeGeneratingCard,
  makeInput,
  makeTextarea,
  setLabelWithRobotIcon,
} from "../dom.js";
import { appHooks, runtime, state } from "../state.js";
import {
  clampWeight,
  evaluateWhatIf,
  findTippingPoint,
  seriesIndexForCriterion,
  weightsSignature,
} from "./sensitivity.js";

let _saveStressTimer = null;

// ── Shared Standings Widget (Stacked Breakdown + Live What-If Sensitivity) ───

export function renderStandingsCard(container, dec, analysis) {
  if (!analysis || !analysis.rankings || analysis.rankings.length === 0) return;

  const criteria = Array.isArray(dec.criteria) ? dec.criteria : [];
  /** @type {Record<string, number>} */
  const savedWeights = {};
  for (const c of criteria) {
    savedWeights[c.id] = clampWeight(c.weight);
  }
  const savedSig = weightsSignature(criteria);
  if (state.whatIfSavedSig !== savedSig) {
    state.whatIfWeights = null;
    state.whatIfSavedSig = savedSig;
  }

  /** @returns {Record<string, number>} */
  const getWorkingWeights = () => {
    if (!state.whatIfWeights) return { ...savedWeights };
    /** @type {Record<string, number>} */
    const out = {};
    for (const c of criteria) {
      out[c.id] = clampWeight(state.whatIfWeights[c.id] ?? savedWeights[c.id]);
    }
    return out;
  };

  /** @param {Record<string, number>} wMap */
  const isDirtyWeights = (wMap) => criteria.some((c) => wMap[c.id] !== savedWeights[c.id]);

  const card = document.createElement("div");
  card.className = "card standings-card";

  const head = document.createElement("div");
  head.className = "card-head";
  const titleWrap = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = "Current Picture";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  const hasAnyScore = analysis.rankings.some((r) => r.weighted_score !== null);
  sub.textContent =
    analysis.criteria_count > 0
      ? `${analysis.coverage_pct}% rated across ${analysis.criteria_count} factor${analysis.criteria_count === 1 ? "" : "s"}${hasAnyScore ? " · Tap a factor to isolate it" : ""}`
      : "Add a couple of key factors to compare cleanly.";
  titleWrap.append(h3, sub);

  const closenessBadge = document.createElement("span");
  closenessBadge.className = "badge";
  head.append(titleWrap, closenessBadge);
  card.append(head);

  const legendBar = document.createElement("div");
  legendBar.className = "tb-stacked-legend tb-chip-bar";
  legendBar.setAttribute("role", "group");
  legendBar.setAttribute("aria-label", "Highlight criterion contribution");
  card.append(legendBar);

  const list = document.createElement("div");
  list.className = "standings-list";
  card.append(list);

  const calloutsWrap = document.createElement("div");
  calloutsWrap.className = "stack-sm";
  card.append(calloutsWrap);

  // What-If Sandbox refs (created if >= 2 criteria and >= 2 scored options)
  const scoredEligibleCount = analysis.rankings.filter(
    (r) => !r.dealbreaker_failed && r.weighted_score !== null,
  ).length;
  const showWhatIf = criteria.length >= 2 && scoredEligibleCount >= 2;

  /** @type {HTMLElement | null} */
  let tippingEl = null;
  /** @type {HTMLElement | null} */
  let sandboxStatusEl = null;
  /** @type {HTMLButtonElement | null} */
  let resetBtn = null;
  /** @type {HTMLButtonElement | null} */
  let applyBtn = null;
  /** @type {Map<string, { input: HTMLInputElement, readout: HTMLElement }>} */
  const sliderRefs = new Map();

  const paintStandings = () => {
    const wMap = getWorkingWeights();
    const dirty = isDirtyWeights(wMap);
    const evalRes = evaluateWhatIf(analysis.rankings, criteria, wMap);
    const highlighted = state.standingsHighlightCriterionId;

    // Closeness badge
    /** @type {Record<string, [string, string]>} */
    const closenessMap = {
      clear_lead: ["Clear Lead", "badge-ok"],
      moderate_lead: ["Slight Lead", "badge-accent"],
      close_call: ["Close Call", "badge-warm"],
      unscored: ["Unscored", ""],
      single: ["1 Option", ""],
      none: ["Draft", ""],
    };
    const [baseLabel, cCls] = closenessMap[evalRes.closeness] || ["Draft", ""];
    closenessBadge.className = `badge ${cCls} num`;
    closenessBadge.textContent =
      evalRes.gapPoints !== null && ["clear_lead", "moderate_lead", "close_call"].includes(evalRes.closeness)
        ? `${baseLabel} (+${evalRes.gapPoints.toFixed(1)})`
        : baseLabel;

    // Tap-to-isolate criterion legend
    legendBar.replaceChildren();
    legendBar.hidden = !(criteria.length > 0 && hasAnyScore);
    if (!legendBar.hidden) {
      criteria.forEach((c, cIdx) => {
        const seriesIdx = seriesIndexForCriterion(cIdx);
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "tb-chip";
        chip.setAttribute("aria-pressed", String(highlighted === c.id));
        const dot = document.createElement("span");
        dot.className = "swatch-dot";
        dot.style.background = `var(--tb-series-${seriesIdx})`;
        dot.setAttribute("aria-hidden", "true");
        const lbl = document.createElement("span");
        lbl.textContent = `${c.name} (${wMap[c.id]}/5)`;
        chip.append(dot, lbl);
        chip.addEventListener("click", () => {
          state.standingsHighlightCriterionId = state.standingsHighlightCriterionId === c.id ? "" : c.id;
          paintStandings();
        });
        legendBar.append(chip);
      });
    }

    // Ranked option rows with CORE-4 stacked contribution bars & delta badges
    list.replaceChildren();
    evalRes.rankings.forEach((r, idx) => {
      const isLeader = idx === 0 && !r.dealbreaker_failed && r.weighted_score !== null;
      const row = document.createElement("div");
      row.className = `standing-row${isLeader ? " leader" : ""}`;

      const rHead = document.createElement("div");
      rHead.className = "standing-head";

      const left = document.createElement("div");
      left.className = "standing-title-row";
      const rankNum = document.createElement("span");
      rankNum.className = "rank-index num";
      rankNum.textContent = String(idx + 1);
      const name = document.createElement("strong");
      name.textContent = r.title;
      left.append(rankNum, name);

      if (r.dealbreaker_failed) {
        const db = document.createElement("span");
        db.className = "badge badge-danger";
        db.textContent = "Fails Must-Have";
        db.title = "Marked as failing a Must-Have requirement";
        left.append(db);
      }
      if (r.gut_reaction) {
        const gut = document.createElement("span");
        gut.className = `badge ${r.gut_reaction === "relief" ? "badge-ok" : r.gut_reaction === "dread" ? "badge-danger" : ""}`;
        gut.textContent = `Gut: ${r.gut_reaction[0].toUpperCase() + r.gut_reaction.slice(1)}`;
        left.append(gut);
      }

      const right = document.createElement("div");
      right.className = "standing-score-wrap";
      if (dirty && r.weighted_score !== null && Math.abs(r.delta) >= 0.1) {
        const dPill = document.createElement("span");
        dPill.className = `tb-delta ${r.delta > 0 ? "tb-delta-pos" : "tb-delta-neg"}`;
        dPill.textContent = `${r.delta > 0 ? "+" : ""}${r.delta.toFixed(1)}`;
        right.append(dPill);
      }
      const scoreTxt = document.createElement("span");
      scoreTxt.className = "num tiny standing-score-val";
      scoreTxt.textContent = r.weighted_score !== null ? `${r.weighted_score.toFixed(1)} / 100` : "Not rated";
      right.append(scoreTxt);

      rHead.append(left, right);

      // CORE-4 stacked bar
      const track = document.createElement("div");
      track.className = `tb-stacked-bar standing-stacked-bar${r.dealbreaker_failed ? " is-failed" : ""}`;
      track.setAttribute("role", "img");
      track.setAttribute(
        "aria-label",
        r.weighted_score !== null
          ? `${r.title} weighted breakdown totaling ${r.weighted_score.toFixed(1)} out of 100`
          : `${r.title} not yet rated`,
      );

      if (r.weighted_score !== null && criteria.length > 0) {
        criteria.forEach((c, cIdx) => {
          const contrib = r.contributions[c.id];
          if (!contrib || contrib.points <= 0) return;
          const seg = document.createElement("span");
          seg.className = "tb-stacked-seg";
          seg.dataset.series = String(seriesIndexForCriterion(cIdx));
          if (highlighted && highlighted !== c.id) {
            seg.dataset.dim = "true";
          }
          seg.style.setProperty("--seg", `${Math.max(0, Math.min(100, contrib.points)).toFixed(2)}%`);
          seg.title = `${c.name}: +${contrib.points.toFixed(1)} pts (rated ${contrib.score}/5, weight ${contrib.weight}/5)`;
          track.append(seg);
        });
      }

      row.append(rHead, track);

      // Numeric contribution breakdown (ensures color is never the sole cue)
      if (r.weighted_score !== null && criteria.length > 0) {
        const ratedCrits = criteria.filter((c) => Boolean(r.contributions[c.id]));
        if (ratedCrits.length > 0) {
          const breakdown = document.createElement("div");
          breakdown.className = "seg-breakdown num";
          for (const c of ratedCrits) {
            const contrib = r.contributions[c.id];
            const part = document.createElement("span");
            if (highlighted === c.id) part.className = "hi";
            part.textContent = `${c.name}: +${contrib.points.toFixed(1)}`;
            breakdown.append(part);
          }
          row.append(breakdown);
        }
      }

      list.append(row);
    });

    // Key driver + ALL readiness hints (never dropping dealbreaker warnings)
    calloutsWrap.replaceChildren();
    const activeKeyDriver = evalRes.keyDriver || (!dirty ? analysis.key_driver : null);
    if (activeKeyDriver) {
      const kdBox = document.createElement("div");
      kdBox.className = "hint-callout key-driver-callout";
      const kdTitle = document.createElement("strong");
      kdTitle.textContent = `Primary swing factor: ${activeKeyDriver.criterion_name}`;
      const kdDesc = document.createElement("span");
      kdDesc.textContent = `Swings the gap between #1 and #2 by ${Number(activeKeyDriver.swing_points).toFixed(1)} pts in favor of ${activeKeyDriver.favors_title}.`;
      kdBox.append(kdTitle, kdDesc);
      calloutsWrap.append(kdBox);
    }

    const hints = Array.isArray(analysis.readiness_hints) ? analysis.readiness_hints : [];
    for (const hintText of hints) {
      if (!hintText) continue;
      // Skip stale lead copy while previewing dirty what-if weights, but ALWAYS keep dealbreaker warnings
      const isDealbreakerHint = /^dealbreaker/i.test(hintText);
      if (dirty && !isDealbreakerHint) continue;
      const callout = document.createElement("div");
      callout.className = isDealbreakerHint ? "hint-callout hint-callout-danger" : "hint-callout";
      callout.textContent = hintText;
      calloutsWrap.append(callout);
    }

    // Update tipping point & sandbox controls if mounted
    if (showWhatIf && tippingEl && sandboxStatusEl && resetBtn && applyBtn) {
      const tip = findTippingPoint(analysis.rankings, criteria, wMap);
      tippingEl.replaceChildren();
      if (!tip && evalRes.leader) {
        tippingEl.className = "hint-callout hint-callout-ok";
        const strong = document.createElement("strong");
        strong.textContent = "Robust lead";
        const span = document.createElement("span");
        span.textContent = `${evalRes.leader.title} stays #1 across any single priority weight shift (1–5).`;
        tippingEl.append(strong, span);
      } else if (tip) {
        tippingEl.className = "hint-callout hint-callout-warm";
        const dir = tip.toWeight > tip.fromWeight ? "Raising" : "Lowering";
        const strong = document.createElement("strong");
        strong.textContent = `Sensitive to ${tip.criterionName}`;
        const span = document.createElement("span");
        span.textContent = `${dir} ${tip.criterionName} from ${tip.fromWeight}/5 to ${tip.toWeight}/5 flips #1 to ${tip.newLeaderTitle} (+${tip.newGap.toFixed(1)} pts).`;
        tippingEl.append(strong, span);
      }

      resetBtn.disabled = !dirty;
      applyBtn.disabled = !dirty;
      sandboxStatusEl.textContent = dirty
        ? "Previewing what-if weights (saved weights untouched)"
        : "Matches saved weights";
    }
  };

  if (showWhatIf) {
    const det = document.createElement("details");
    det.className = "tb-disclosure whatif-disclosure";
    det.open = Boolean(state.whatIfOpen);
    det.addEventListener("toggle", () => {
      state.whatIfOpen = det.open;
    });

    const sum = makeDisclosureSummary("What-if weight sensitivity", "test if the lead holds");

    const body = document.createElement("div");
    body.className = "whatif-body";

    tippingEl = document.createElement("div");
    tippingEl.className = "hint-callout";
    body.append(tippingEl);

    const slidersWrap = document.createElement("div");
    slidersWrap.className = "whatif-sliders";

    const syncSliderVisual = (slider, val) => {
      slider.style.setProperty("--attr-min", slider.min || "1");
      slider.style.setProperty("--attr-max", slider.max || "5");
      slider.style.setProperty("--control-value", String(val));
      slider.setAttribute("aria-valuetext", `${val} out of 5`);
    };

    const initWeights = getWorkingWeights();
    criteria.forEach((c, cIdx) => {
      const seriesIdx = seriesIndexForCriterion(cIdx);
      const curW = initWeights[c.id];
      const row = document.createElement("div");
      row.className = "whatif-slider-row";

      const sliderId = `whatif-range-${dec.id}-${c.id}`;
      const lbl = document.createElement("label");
      lbl.className = "whatif-slider-label";
      lbl.htmlFor = sliderId;
      const dot = document.createElement("span");
      dot.className = "swatch-dot";
      dot.style.background = `var(--tb-series-${seriesIdx})`;
      dot.setAttribute("aria-hidden", "true");
      const nameSpan = document.createElement("span");
      nameSpan.textContent = c.name;
      lbl.append(dot, nameSpan);

      const inp = makeInput("range");
      inp.id = sliderId;
      inp.className = "tb-range";
      inp.min = "1";
      inp.max = "5";
      inp.step = "1";
      inp.value = String(curW);
      inp.style.setProperty("--slider-fill-color", `var(--tb-series-${seriesIdx})`);
      syncSliderVisual(inp, curW);

      const readout = document.createElement("span");
      readout.className = "whatif-slider-val num tiny muted";
      readout.textContent =
        curW !== savedWeights[c.id] ? `${curW}/5 (was ${savedWeights[c.id]})` : `${curW} / 5`;

      inp.addEventListener("input", () => {
        const nextVal = clampWeight(inp.value);
        syncSliderVisual(inp, nextVal);
        const nextMap = getWorkingWeights();
        nextMap[c.id] = nextVal;
        state.whatIfWeights = isDirtyWeights(nextMap) ? nextMap : null;
        readout.textContent =
          nextVal !== savedWeights[c.id] ? `${nextVal}/5 (was ${savedWeights[c.id]})` : `${nextVal} / 5`;
        paintStandings();
      });

      sliderRefs.set(c.id, { input: inp, readout });
      row.append(lbl, inp, readout);
      slidersWrap.append(row);
    });
    body.append(slidersWrap);

    const foot = document.createElement("div");
    foot.className = "whatif-foot";
    sandboxStatusEl = document.createElement("span");
    sandboxStatusEl.className = "muted tiny";

    const footBtns = document.createElement("div");
    footBtns.className = "action-row";

    resetBtn = document.createElement("button");
    resetBtn.type = "button";
    resetBtn.className = "btn btn-secondary btn-sm";
    const resetSpan = document.createElement("span");
    resetSpan.textContent = "Reset to saved";
    resetBtn.append(resetSpan);
    resetBtn.addEventListener("click", () => {
      state.whatIfWeights = null;
      for (const c of criteria) {
        const ref = sliderRefs.get(c.id);
        if (!ref) continue;
        const sw = savedWeights[c.id];
        ref.input.value = String(sw);
        syncSliderVisual(ref.input, sw);
        ref.readout.textContent = `${sw} / 5`;
      }
      paintStandings();
      ariaNotify("Reset what-if weights to saved values.");
    });

    applyBtn = document.createElement("button");
    applyBtn.type = "button";
    applyBtn.className = "btn btn-primary btn-sm";
    const applySpan = document.createElement("span");
    applySpan.textContent = "Apply weights";
    applyBtn.append(applySpan);
    applyBtn.addEventListener("click", async () => {
      const wMap = getWorkingWeights();
      const changed = criteria.filter((c) => wMap[c.id] !== savedWeights[c.id]);
      if (changed.length === 0) return;
      if (applyBtn) applyBtn.disabled = true;
      if (resetBtn) resetBtn.disabled = true;
      try {
        let lastResp = null;
        for (const c of changed) {
          lastResp = await api(
            `/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(c.id)}`,
            { method: "PATCH", body: { weight: wMap[c.id] } },
          );
        }
        state.whatIfWeights = null;
        if (lastResp && state.currentDecision?.id === dec.id) {
          const keepStep = state.currentDecision.current_step;
          setCurrentBundle({ ...lastResp.decision, current_step: keepStep }, lastResp.analysis);
        }
        appHooks.renderWorkbench();
        showToast("Priority weights updated.");
      } catch (err) {
        if (applyBtn) applyBtn.disabled = false;
        if (resetBtn) resetBtn.disabled = false;
        showToast(err.message || "Could not save weights.");
      }
    });

    footBtns.append(resetBtn, applyBtn);
    foot.append(sandboxStatusEl, footBtns);
    body.append(foot);

    det.append(sum, body);
    card.append(det);
  }

  paintStandings();
  container.append(card);
}

// ── Shared One-Criterion-at-a-Time / Grid Scorer ─────────────────────────────

export function renderOneCriterionScorer(container, dec, { quickScale = false, autoDraft = false } = {}) {
  const activeOpts = (dec.options || []).filter((o) => o.status === "active");
  const criteria = dec.criteria || [];
  if (activeOpts.length === 0 || criteria.length === 0) return;

  const scoreLookup = new Map();
  for (const s of dec.scores || []) {
    scoreLookup.set(`${s.option_id}:${s.criterion_id}`, s);
  }

  const totalPairs = activeOpts.length * criteria.length;
  const missingKeys = [];
  for (const o of activeOpts) {
    for (const c of criteria) {
      if (!scoreLookup.has(`${o.id}:${c.id}`)) {
        missingKeys.push(`${o.id}:${c.id}`);
      }
    }
  }
  const scoredCount = totalPairs - missingKeys.length;
  const missingSig = missingKeys.length > 0 ? `${dec.id}:${missingKeys.join(",")}` : "";
  const isGeneratingScores = state.generatingScoresFor === dec.id;

  if (autoDraft && missingSig && !isGeneratingScores && !state.autoGenScoresTried.has(missingSig)) {
    window.queueMicrotask(() =>
      generateScoresForDecision(dec, {
        onlyMissing: scoredCount > 0,
        missingSig,
        silent: true,
      }),
    );
  }

  const card = document.createElement("div");
  card.className = "card scorer-card";

  const idx = Math.max(0, Math.min(criteria.length - 1, state.scoreFocusIndex));

  const topHead = document.createElement("div");
  topHead.className = "card-head scorer-card-head";
  const headLeft = document.createElement("div");
  headLeft.className = "scorer-head-left";
  const h3 = document.createElement("h3");
  h3.className = state.scoreViewMode === "focus" ? "scorer-desktop-title" : "";
  h3.textContent = quickScale ? "Rate One Factor at a Time" : "Score One Priority at a Time";
  headLeft.append(h3);
  if (state.scoreViewMode === "focus") {
    const mobileEyebrow = document.createElement("span");
    mobileEyebrow.className = "eyebrow scorer-mobile-eyebrow";
    mobileEyebrow.textContent = `${quickScale ? "Factor" : "Priority"} ${idx + 1} of ${criteria.length}`;
    headLeft.append(mobileEyebrow);
  }

  const headActs = document.createElement("div");
  headActs.className = "action-row scorer-head-actions";
  const draftScoresBtn = document.createElement("button");
  draftScoresBtn.type = "button";
  draftScoresBtn.className = "btn btn-ai btn-sm";
  draftScoresBtn.disabled = isGeneratingScores;
  const hasMissing = missingKeys.length > 0;
  setLabelWithRobotIcon(
    draftScoresBtn,
    isGeneratingScores
      ? "Drafting..."
      : scoredCount === 0
        ? "Draft Scores"
        : hasMissing
          ? "Fill Missing"
          : "Re-draft",
  );
  draftScoresBtn.addEventListener("click", () =>
    generateScoresForDecision(dec, { onlyMissing: scoredCount > 0 && hasMissing }),
  );

  const toggleBtn = document.createElement("button");
  toggleBtn.type = "button";
  toggleBtn.className = "btn btn-ghost btn-sm";
  const toggleSpan = document.createElement("span");
  toggleSpan.textContent = state.scoreViewMode === "focus" ? "Overview Grid" : "One-at-a-Time";
  toggleBtn.append(toggleSpan);
  toggleBtn.addEventListener("click", () => {
    state.scoreViewMode = state.scoreViewMode === "focus" ? "grid" : "focus";
    appHooks.renderWorkbench();
  });
  headActs.append(draftScoresBtn, toggleBtn);
  topHead.append(headLeft, headActs);
  card.append(topHead);

  if (isGeneratingScores) {
    card.append(
      makeGeneratingCard(
        scoredCount === 0
          ? "Drafting tentative starting scores for you to react to…"
          : "Drafting scores for unscored priorities…",
        scoredCount === 0
          ? ""
          : "Existing ratings are preserved.",
      ),
    );
    if (scoredCount === 0) {
      container.append(card);
      return;
    }
  }

  const saveScore = async (optionId, criterionId, scoreVal, dealbreakerFailed = false, note = "") => {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/scores`, {
      method: "PUT",
      body: {
        option_id: optionId,
        criterion_id: criterionId,
        score: scoreVal,
        dealbreaker_failed: dealbreakerFailed,
        note,
      },
    });
    setCurrentBundle(data.decision, data.analysis);
    appHooks.renderWorkbench();
  };

  if (state.scoreViewMode === "grid") {
    const wrap = document.createElement("div");
    wrap.className = "table-wrapper stackable";
    const table = document.createElement("table");
    table.className = "matrix-table";
    const thead = document.createElement("thead");
    const hr = document.createElement("tr");
    const corner = document.createElement("th");
    corner.scope = "col";
    corner.textContent = "Option";
    hr.append(corner);
    for (const c of criteria) {
      const th = document.createElement("th");
      th.scope = "col";
      th.textContent = `${c.name} (${c.weight}/5)`;
      hr.append(th);
    }
    thead.append(hr);
    const tbody = document.createElement("tbody");
    for (const o of activeOpts) {
      const tr = document.createElement("tr");
      const rth = document.createElement("th");
      rth.scope = "row";
      rth.textContent = o.title;
      tr.append(rth);
      for (const c of criteria) {
        const td = document.createElement("td");
        td.dataset.label = c.name;
        const existing = scoreLookup.get(`${o.id}:${c.id}`);
        const sel = document.createElement("select");
        sel.setAttribute("aria-label", `${o.title} on ${c.name}`);
        const optsList = quickScale
          ? [
              ["", "—"],
              ["1", "Weak"],
              ["3", "Okay"],
              ["5", "Strong"],
            ]
          : [
              ["", "—"],
              ["1", "1 · Poor"],
              ["2", "2 · Weak"],
              ["3", "3 · Okay"],
              ["4", "4 · Good"],
              ["5", "5 · Great"],
            ];
        for (const [val, lbl] of optsList) {
          const optEl = document.createElement("option");
          optEl.value = val;
          optEl.textContent = lbl;
          if (existing && String(existing.score) === val) optEl.selected = true;
          sel.append(optEl);
        }
        sel.addEventListener("change", () => {
          if (!sel.value) return;
          saveScore(o.id, c.id, Number(sel.value), Boolean(existing?.dealbreaker_failed), existing?.note || "");
        });
        td.append(sel);
        tr.append(td);
      }
      tbody.append(tr);
    }
    table.append(thead, tbody);
    wrap.append(table);
    card.append(wrap);
    container.append(card);
    return;
  }

  // Focus Mode: ONE criterion at a time
  const crit = criteria[idx];

  const focusHead = document.createElement("div");
  focusHead.className = "criterion-focus-head";
  const critInfo = document.createElement("div");
  critInfo.className = "criterion-focus-info";
  const critTitleRow = document.createElement("div");
  critTitleRow.className = "criterion-focus-title-row";
  const critTitle = document.createElement("strong");
  critTitle.className = "criterion-focus-name";
  const idxPrefix = document.createElement("span");
  idxPrefix.className = "criterion-focus-index";
  idxPrefix.textContent = `${idx + 1} of ${criteria.length}: `;
  critTitle.append(idxPrefix, document.createTextNode(crit.name));

  const critBadges = document.createElement("div");
  critBadges.className = "criterion-focus-badges";
  const wBadge = document.createElement("span");
  wBadge.className = "badge badge-accent";
  wBadge.textContent = `Weight ${crit.weight}/5`;
  critBadges.append(wBadge);
  if (crit.is_dealbreaker) {
    const db = document.createElement("span");
    db.className = "badge badge-danger";
    db.textContent = "Must-Have";
    critBadges.append(db);
  }
  critTitleRow.append(critTitle, critBadges);
  critInfo.append(critTitleRow);
  if (crit.description) {
    const d = document.createElement("p");
    d.className = "muted tiny criterion-focus-desc";
    d.textContent = crit.description;
    critInfo.append(d);
  }
  if (crit.is_dealbreaker) {
    const hint = document.createElement("p");
    hint.className = "muted tiny criterion-focus-hint";
    hint.textContent = "Flag any option that fails this requirement.";
    critInfo.append(hint);
  }

  const navBtns = document.createElement("div");
  navBtns.className = "criterion-focus-nav";
  const prevBtn = document.createElement("button");
  prevBtn.type = "button";
  prevBtn.className = "btn btn-secondary btn-sm criterion-stepper-btn";
  prevBtn.setAttribute("aria-label", "Previous priority");
  const prevSpan = document.createElement("span");
  prevSpan.className = "stepper-label";
  prevSpan.textContent = "Prev";
  prevBtn.append(tbIcon("arrow-left", "sm"), prevSpan);
  prevBtn.disabled = idx === 0;
  prevBtn.addEventListener("click", () => {
    state.scoreFocusIndex = Math.max(0, idx - 1);
    appHooks.renderWorkbench();
  });
  const nextBtn = document.createElement("button");
  nextBtn.type = "button";
  nextBtn.className = "btn btn-secondary btn-sm criterion-stepper-btn";
  nextBtn.setAttribute("aria-label", "Next priority");
  const nextSpan = document.createElement("span");
  nextSpan.className = "stepper-label";
  nextSpan.textContent = "Next";
  nextBtn.append(nextSpan, tbIcon("arrow-right", "sm"));
  nextBtn.disabled = idx >= criteria.length - 1;
  nextBtn.addEventListener("click", () => {
    state.scoreFocusIndex = Math.min(criteria.length - 1, idx + 1);
    appHooks.renderWorkbench();
  });
  navBtns.append(prevBtn, nextBtn);
  focusHead.append(critInfo, navBtns);
  card.append(focusHead);

  const rowsWrap = document.createElement("div");
  rowsWrap.className = "stack-sm";
  for (const opt of activeOpts) {
    const existing = scoreLookup.get(`${opt.id}:${crit.id}`);
    const row = document.createElement("div");
    row.className = "score-row score-row-option";

    const lblWrap = document.createElement("div");
    lblWrap.className = "score-row-label";
    const oTitle = document.createElement("strong");
    oTitle.textContent = opt.title;
    lblWrap.append(oTitle);
    if (existing?.note) {
      const nEl = document.createElement("span");
      nEl.className = "muted tiny score-row-note";
      nEl.textContent = existing.note;
      lblWrap.append(nEl);
    } else if (opt.summary) {
      const oSum = document.createElement("span");
      oSum.className = "muted tiny score-row-note";
      oSum.textContent = opt.summary;
      lblWrap.append(oSum);
    }

    const controls = document.createElement("div");
    controls.className = "score-controls";

    const scale = quickScale
      ? [
          { score: 1, label: "Weak", tone: "warm" },
          { score: 3, label: "Okay", tone: "" },
          { score: 5, label: "Strong", tone: "ok" },
        ]
      : [
          { score: 1, label: "1", tone: "warm" },
          { score: 2, label: "2", tone: "" },
          { score: 3, label: "3", tone: "" },
          { score: 4, label: "4", tone: "" },
          { score: 5, label: "5", tone: "ok" },
        ];

    const seg = document.createElement("div");
    seg.className = `tb-segmented score-seg score-seg-${scale.length}`;
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-label", `Score ${opt.title} on ${crit.name}`);
    const snappedExisting = existing
      ? quickScale
        ? Number(existing.score) <= 2
          ? 1
          : Number(existing.score) >= 4
            ? 5
            : 3
        : Number(existing.score)
      : null;
    for (const item of scale) {
      const b = document.createElement("button");
      b.type = "button";
      const isSelected = snappedExisting === item.score;
      b.setAttribute("aria-pressed", String(Boolean(isSelected)));
      if (item.tone) b.dataset.tone = item.tone;
      const sp = document.createElement("span");
      sp.textContent = item.label;
      b.append(sp);
      b.addEventListener("click", () => {
        const nextNote = existing && Number(existing.score) === item.score ? existing.note || "" : "";
        saveScore(opt.id, crit.id, item.score, Boolean(existing?.dealbreaker_failed), nextNote);
      });
      seg.append(b);
    }
    controls.append(seg);

    if (crit.is_dealbreaker) {
      const foot = document.createElement("div");
      foot.className = "score-row-dealbreaker-foot";
      const scaleHint = document.createElement("span");
      scaleHint.className = "score-scale-hint tiny muted";
      scaleHint.textContent = quickScale ? "Weak · Strong" : "1 Poor · 5 Great";
      const failBtn = document.createElement("button");
      failBtn.type = "button";
      const failed = Boolean(existing?.dealbreaker_failed);
      failBtn.className = `btn btn-sm ${failed ? "btn-danger" : "btn-ghost"}`;
      failBtn.setAttribute("aria-pressed", String(failed));
      if (failed) {
        const lbl = document.createElement("span");
        lbl.textContent = "Fails must-have";
        failBtn.append(tbIcon("close", "sm"), lbl);
      } else {
        const lbl = document.createElement("span");
        lbl.textContent = "Breaks must-have";
        failBtn.append(lbl);
      }
      failBtn.title = "Mark this option as failing this Must-Have requirement (moves it below viable options in standings)";
      failBtn.addEventListener("click", () => {
        saveScore(opt.id, crit.id, existing?.score || 1, !failed, existing?.note || "");
      });
      foot.append(scaleHint, failBtn);
      controls.append(foot);
    }

    row.append(lblWrap, controls);
    rowsWrap.append(row);
  }
  card.append(rowsWrap);
  container.append(card);
}

// ── Gut-Check Widget ─────────────────────────────────────────────────────────

export function renderGutCheckCard(container, dec) {
  const activeOpts = (dec.options || []).filter((o) => o.status === "active");
  if (activeOpts.length < 2) return;

  const card = document.createElement("div");
  card.className = "card";
  const head = document.createElement("div");
  head.className = "card-head";
  const text = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = "Gut Check";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent = "Immediate reaction to each option.";
  text.append(h3, sub);
  head.append(text);
  card.append(head);

  const grid = document.createElement("div");
  grid.className = "gut-grid";
  for (const opt of activeOpts) {
    const gc = document.createElement("div");
    gc.className = "gut-card";
    const title = document.createElement("strong");
    title.textContent = opt.title;
    const seg = document.createElement("div");
    seg.className = "tb-segmented tb-segmented-full";
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-label", `Gut reaction for ${opt.title}`);

    const noteWrap = document.createElement("div");
    noteWrap.className = "gut-note-field";
    const noteId = `gut-note-${dec.id}-${opt.id}`;
    const noteLbl = document.createElement("label");
    noteLbl.className = "visually-hidden";
    noteLbl.htmlFor = noteId;
    noteLbl.textContent = `Gut-check note for ${opt.title}`;
    const noteIn = makeInput("text", "One-line gut note (optional)");
    noteIn.id = noteId;
    noteIn.name = "gut_note";
    noteIn.className = "gut-note-input";
    noteIn.maxLength = 300;
    noteIn.enterKeyHint = "done";
    noteIn.value = opt.gut_note || "";

    let lastSavedNote = (opt.gut_note || "").trim();
    let inFlightNote = null;
    const persistGutNote = async (rawVal) => {
      const clean = String(rawVal || "").trim().slice(0, 300);
      if (clean === lastSavedNote || clean === inFlightNote) return;
      inFlightNote = clean;
      opt.gut_note = clean;
      const myEpoch = ++runtime.gutCheckEpoch;
      runtime.gutOptEpochs.set(opt.id, myEpoch);
      try {
        await api(
          `/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}`,
          {
            method: "PATCH",
            body: { gut_note: clean },
          },
        );
        lastSavedNote = clean;
        if (state.currentDecision?.id !== dec.id) return;
        if (runtime.gutOptEpochs.get(opt.id) !== myEpoch) return;
        const curOpt = (state.currentDecision.options || []).find((o) => o.id === opt.id);
        if (curOpt) curOpt.gut_note = clean;
        const liveInput = $(noteId);
        if (liveInput && document.activeElement !== liveInput && liveInput.value.trim() !== clean) {
          liveInput.value = clean;
        }
      } catch (err) {
        if (state.currentDecision?.id === dec.id && runtime.gutOptEpochs.get(opt.id) === myEpoch) {
          showToast(err.message || "Could not save gut note.");
        }
      } finally {
        if (inFlightNote === clean) inFlightNote = null;
      }
    };

    const queueGutNoteSave = (immediate = false) => {
      const val = noteIn.value;
      opt.gut_note = val.trim().slice(0, 300);
      const prev = runtime.gutNoteTimers.get(opt.id);
      if (prev) clearTimeout(prev.timer);
      if (immediate) {
        runtime.gutNoteTimers.delete(opt.id);
        void persistGutNote(val);
      } else {
        const timer = window.setTimeout(() => {
          runtime.gutNoteTimers.delete(opt.id);
          void persistGutNote(noteIn.value);
        }, 450);
        runtime.gutNoteTimers.set(opt.id, { decId: dec.id, timer });
      }
    };

    noteIn.addEventListener("input", () => queueGutNoteSave(false));
    noteIn.addEventListener("change", () => queueGutNoteSave(true));
    noteIn.addEventListener("blur", () => queueGutNoteSave(true));
    noteIn.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        queueGutNoteSave(true);
        noteIn.blur();
      }
    });
    noteWrap.append(noteLbl, noteIn);

    for (const [val, label, tone] of [
      ["relief", "Relief", "ok"],
      ["neutral", "Neutral", ""],
      ["dread", "Dread", "danger"],
    ]) {
      const b = document.createElement("button");
      b.type = "button";
      const active = opt.gut_reaction === val;
      b.setAttribute("aria-pressed", String(active));
      if (tone) b.dataset.tone = tone;
      const sp = document.createElement("span");
      sp.textContent = label;
      b.append(sp);
      b.addEventListener("click", async () => {
        const pending = runtime.gutNoteTimers.get(opt.id);
        if (pending) {
          clearTimeout(pending.timer);
          runtime.gutNoteTimers.delete(opt.id);
        }
        const nextVal = active ? "" : val;
        const cleanNote = noteIn.value.trim().slice(0, 300);
        const myEpoch = ++runtime.gutCheckEpoch;
        runtime.gutOptEpochs.set(opt.id, myEpoch);
        try {
          const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}`, {
            method: "PATCH",
            body: { gut_reaction: nextVal, gut_note: cleanNote },
          });
          lastSavedNote = cleanNote;
          if (state.currentDecision?.id !== dec.id) return;
          if (myEpoch === runtime.gutCheckEpoch) {
            setCurrentBundle(data.decision, data.analysis);
            appHooks.renderWorkbench();
          } else if (runtime.gutOptEpochs.get(opt.id) === myEpoch) {
            const curOpt = (state.currentDecision.options || []).find((o) => o.id === opt.id);
            if (curOpt) {
              curOpt.gut_reaction = nextVal;
              curOpt.gut_note = cleanNote;
            }
            const curRank = (state.currentAnalysis?.rankings || []).find((r) => r.option_id === opt.id);
            if (curRank) curRank.gut_reaction = nextVal;
            appHooks.renderWorkbench();
          }
        } catch (err) {
          if (state.currentDecision?.id === dec.id && runtime.gutOptEpochs.get(opt.id) === myEpoch) {
            showToast(err.message || "Could not update gut check.");
          }
        }
      });
      seg.append(b);
    }
    gc.append(title, seg, noteWrap);
    grid.append(gc);
  }
  card.append(grid);
  container.append(card);
}

// ── Deep Step 4: Score One Criterion at a Time & Stress-Test ─────────────────

export function renderDeepScoreStep(container, dec, analysis) {
  if ((dec.options || []).filter((o) => o.status === "active").length < 2 || (dec.criteria || []).length === 0) {
    const warn = document.createElement("div");
    warn.className = "card";
    const p = document.createElement("p");
    p.textContent = "Add at least 2 active options (Step 2) and 1 criterion (Step 3) before scoring.";
    warn.append(p);
    container.append(warn);
  } else {
    renderOneCriterionScorer(container, dec, { quickScale: false, autoDraft: false });
    renderStandingsCard(container, dec, analysis);
    renderGutCheckCard(container, dec);
  }

  // Optional Stress-Test Card (collapsible disclosures)
  const stressCard = document.createElement("div");
  stressCard.className = "card";
  const sh3 = document.createElement("h3");
  sh3.textContent = "Stress-Tests";
  const ssub = document.createElement("p");
  ssub.className = "muted tiny";
  ssub.textContent = "Optional checks before committing.";
  stressCard.append(sh3, ssub);

  const st = { ...dec.stress_test };
  const saveStress = () => {
    if (_saveStressTimer) clearTimeout(_saveStressTimer);
    _saveStressTimer = window.setTimeout(async () => {
      try {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, {
          method: "PATCH",
          body: { stress_test: st },
        });
        setCurrentBundle(data.decision, data.analysis);
      } catch {
        // silent
      }
    }, 450);
  };

  // Premortem
  const pmDet = document.createElement("details");
  pmDet.className = "tb-disclosure";
  pmDet.open = Boolean(st.premortem || st.mitigation);
  const pmSum = makeDisclosureSummary("Premortem", "What could go wrong in 6 months?");
  const pmBody = document.createElement("div");
  pmBody.className = "disclosure-body";
  const pmTa = makeTextarea("Most likely way the top option could fail...", 2, "tb-autogrow commit-reason-input");
  pmTa.value = st.premortem || "";
  pmTa.addEventListener("input", () => {
    st.premortem = pmTa.value;
    saveStress();
  });
  const mitIn = makeTextarea("Safeguard or exit plan...", 1, "tb-autogrow commit-line-input");
  mitIn.value = st.mitigation || "";
  mitIn.addEventListener("input", () => {
    st.mitigation = mitIn.value;
    saveStress();
  });
  pmBody.append(pmTa, mitIn);
  pmDet.append(pmSum, pmBody);

  // 10/10/10
  const tenDet = document.createElement("details");
  tenDet.className = "tb-disclosure";
  tenDet.open = Boolean(st.ten_days || st.ten_months || st.ten_years);
  const tenSum = makeDisclosureSummary("10 / 10 / 10 Perspective Check");
  const tenBody = document.createElement("div");
  tenBody.className = "disclosure-body";
  for (const [fieldKey, lbl] of [
    ["ten_days", "In 10 days"],
    ["ten_months", "In 10 months"],
    ["ten_years", "In 10 years"],
  ]) {
    const f = document.createElement("div");
    f.className = "field";
    const l = document.createElement("label");
    l.textContent = lbl;
    const inp = makeTextarea(`Expected impact ${lbl.toLowerCase()}`, 1, "tb-autogrow commit-line-input");
    inp.value = st[fieldKey] || "";
    inp.addEventListener("input", () => {
      st[fieldKey] = inp.value;
      saveStress();
    });
    f.append(l, inp);
    tenBody.append(f);
  }
  tenDet.append(tenSum, tenBody);

  // Bounded 15-min Info Check
  const infoDet = document.createElement("details");
  infoDet.className = "tb-disclosure";
  infoDet.open = Boolean(st.info_check);
  const infoSum = makeDisclosureSummary("15-Minute Info Check");
  const infoBody = document.createElement("div");
  infoBody.className = "disclosure-body";
  const infoIn = makeTextarea("One fact to verify in 15 min...", 1, "tb-autogrow commit-line-input");
  infoIn.value = st.info_check || "";
  infoIn.addEventListener("input", () => {
    st.info_check = infoIn.value;
    saveStress();
  });
  const doneLbl = document.createElement("label");
  doneLbl.className = "checkbox-row";
  const doneChk = makeInput("checkbox");
  doneChk.setAttribute("role", "switch");
  doneChk.checked = Boolean(st.info_check_done);
  doneChk.addEventListener("change", () => {
    st.info_check_done = doneChk.checked;
    saveStress();
  });
  const doneTxt = document.createElement("span");
  doneTxt.textContent = "Info check complete";
  doneLbl.append(doneChk, doneTxt);
  infoBody.append(infoIn, doneLbl);
  infoDet.append(infoSum, infoBody);

  stressCard.append(pmDet, tenDet, infoDet);
  container.append(stressCard);
}
