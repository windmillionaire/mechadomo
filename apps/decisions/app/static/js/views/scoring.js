/* Decisions — Shared Scoring, Standings, Gut-Check Widgets & Deep Step 4 */

import { tbIcon } from "toolbox-ui";
import { api, generateScoresForDecision, setCurrentBundle } from "../api.js";
import {
  makeGeneratingCard,
  makeInput,
  makeTextarea,
  setLabelWithIcon,
  setLabelWithRobotIcon,
} from "../dom.js";
import { appHooks, state } from "../state.js";

let _saveStressTimer = null;

// ── Shared Standings Widget ──────────────────────────────────────────────────

export function renderStandingsCard(container, dec, analysis) {
  if (!analysis || !analysis.rankings || analysis.rankings.length === 0) return;
  const card = document.createElement("div");
  card.className = "card";

  const head = document.createElement("div");
  head.className = "card-head";
  const titleWrap = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = "Current Picture";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent =
    analysis.criteria_count > 0
      ? `${analysis.coverage_pct}% rated across ${analysis.criteria_count} factor${analysis.criteria_count === 1 ? "" : "s"}`
      : "Add a couple of key factors to compare cleanly.";
  titleWrap.append(h3, sub);

  const closenessMap = {
    clear_lead: ["Clear Lead", "badge-ok"],
    moderate_lead: ["Slight Lead", "badge-accent"],
    close_call: ["Close Call", "badge-warm"],
    unscored: ["Unscored", ""],
    single: ["1 Option", ""],
    none: ["Draft", ""],
  };
  const [cLabel, cCls] = closenessMap[analysis.closeness] || ["Draft", ""];
  const badge = document.createElement("span");
  badge.className = `badge ${cCls}`;
  badge.textContent = cLabel;
  head.append(titleWrap, badge);
  card.append(head);

  const list = document.createElement("div");
  list.className = "standings-list";
  for (const r of analysis.rankings) {
    const row = document.createElement("div");
    row.className = "standing-row";
    const rHead = document.createElement("div");
    rHead.className = "standing-head";

    const left = document.createElement("div");
    left.className = "inline-row";
    const name = document.createElement("strong");
    name.textContent = r.title;
    left.append(name);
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

    const scoreTxt = document.createElement("span");
    scoreTxt.className = "num tiny muted";
    scoreTxt.textContent = r.weighted_score !== null ? `${r.weighted_score} / 100` : "Not rated";

    rHead.append(left, scoreTxt);

    const track = document.createElement("div");
    track.className = "standing-bar-track";
    const fill = document.createElement("div");
    fill.className = `standing-bar-fill${r.dealbreaker_failed ? " failed" : ""}`;
    const barPct = r.weighted_score !== null ? Math.max(4, Math.min(100, r.weighted_score)) : 0;
    fill.style.setProperty("--bar-scale", String(barPct / 100));
    track.append(fill);

    row.append(rHead, track);
    list.append(row);
  }
  card.append(list);

  if (analysis.readiness_hints?.length) {
    const callout = document.createElement("div");
    callout.className = "hint-callout";
    callout.textContent = analysis.readiness_hints[0];
    card.append(callout);
  }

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
  card.className = "card";

  const topHead = document.createElement("div");
  topHead.className = "card-head";
  const headLeft = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = quickScale ? "Rate One Factor at a Time" : "Score One Priority at a Time";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent =
    scoredCount === 0
      ? "Rate each option on one dimension at a time, or click Draft Starting Scores."
      : "Focus on one dimension at a time — tap any rating to adjust it.";
  headLeft.append(h3, sub);

  const headActs = document.createElement("div");
  headActs.className = "action-row";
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
        ? "Draft Starting Scores"
        : hasMissing
          ? "Fill Missing Scores"
          : "Re-draft Scores",
  );
  draftScoresBtn.addEventListener("click", () =>
    generateScoresForDecision(dec, { onlyMissing: scoredCount > 0 && hasMissing }),
  );

  const toggleBtn = document.createElement("button");
  toggleBtn.type = "button";
  toggleBtn.className = "btn btn-ghost btn-sm";
  toggleBtn.textContent = state.scoreViewMode === "focus" ? "Overview Grid" : "One-at-a-Time";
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
          ? "In a moment you can step through and tweak anything that feels off."
          : "Your existing ratings stay intact — missing bubbles will fill in shortly.",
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
  const idx = Math.max(0, Math.min(criteria.length - 1, state.scoreFocusIndex));
  const crit = criteria[idx];

  const focusHead = document.createElement("div");
  focusHead.className = "criterion-focus-head";
  const critInfo = document.createElement("div");
  const critTitleRow = document.createElement("div");
  critTitleRow.className = "inline-row";
  const critTitle = document.createElement("strong");
  critTitle.textContent = `${idx + 1} of ${criteria.length}: ${crit.name}`;
  const wBadge = document.createElement("span");
  wBadge.className = "badge badge-accent";
  wBadge.textContent = `Weight ${crit.weight}/5`;
  critTitleRow.append(critTitle, wBadge);
  if (crit.is_dealbreaker) {
    const db = document.createElement("span");
    db.className = "badge badge-danger";
    db.textContent = "Must-Have";
    critTitleRow.append(db);
  }
  critInfo.append(critTitleRow);
  if (crit.description) {
    const d = document.createElement("p");
    d.className = "muted tiny";
    d.textContent = crit.description;
    critInfo.append(d);
  }
  if (crit.is_dealbreaker) {
    const hint = document.createElement("p");
    hint.className = "muted tiny";
    hint.textContent = "Marked Must-Have — tap 'Breaks must-have' on any option that doesn't meet this minimum bar.";
    critInfo.append(hint);
  }

  const navBtns = document.createElement("div");
  navBtns.className = "inline-row";
  const prevBtn = document.createElement("button");
  prevBtn.type = "button";
  prevBtn.className = "btn btn-secondary btn-sm";
  setLabelWithIcon(prevBtn, "Prev", "arrow-left", "start");
  prevBtn.disabled = idx === 0;
  prevBtn.addEventListener("click", () => {
    state.scoreFocusIndex = Math.max(0, idx - 1);
    appHooks.renderWorkbench();
  });
  const nextBtn = document.createElement("button");
  nextBtn.type = "button";
  nextBtn.className = "btn btn-secondary btn-sm";
  setLabelWithIcon(nextBtn, "Next", "arrow-right");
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
    row.className = "score-row";

    const lblWrap = document.createElement("div");
    lblWrap.className = "score-row-label";
    const oTitle = document.createElement("strong");
    oTitle.textContent = opt.title;
    lblWrap.append(oTitle);
    if (existing?.note) {
      const nEl = document.createElement("span");
      nEl.className = "muted tiny";
      nEl.textContent = existing.note;
      lblWrap.append(nEl);
    } else if (opt.summary) {
      const oSum = document.createElement("span");
      oSum.className = "muted tiny";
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
    seg.className = "tb-segmented";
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
      controls.append(failBtn);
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
  h3.textContent = "Gut-Check Flip";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent = "Imagine a coin forced you to pick each option right now. Notice your first reaction — relief or dread?";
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
        const nextVal = active ? "" : val;
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}`, {
          method: "PATCH",
          body: { gut_reaction: nextVal },
        });
        setCurrentBundle(data.decision, data.analysis);
        appHooks.renderWorkbench();
      });
      seg.append(b);
    }
    gc.append(title, seg);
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

  // Optional Stress-Test Card (collapsible disclosures to keep cognitive load low!)
  const stressCard = document.createElement("div");
  stressCard.className = "card";
  const sh3 = document.createElement("h3");
  sh3.textContent = "Optional Stress-Tests (Open Only What Helps)";
  const ssub = document.createElement("p");
  ssub.className = "muted tiny";
  ssub.textContent = "Helpful for hard-to-reverse choices — skip if the answer is already clear.";
  stressCard.append(sh3, ssub);

  const st = { ...(dec.stress_test || {}) };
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
  pmDet.className = "disclosure-card";
  pmDet.open = Boolean(st.premortem || st.mitigation);
  const pmSum = document.createElement("summary");
  pmSum.textContent = "Premortem · Suppose 6 months from now this went poorly — why?";
  const pmBody = document.createElement("div");
  pmBody.className = "disclosure-body";
  const pmTa = makeTextarea("What is the most plausible way the top option could disappoint you?", 2);
  pmTa.value = st.premortem || "";
  pmTa.addEventListener("input", () => {
    st.premortem = pmTa.value;
    saveStress();
  });
  const mitIn = makeInput("text", "One simple safeguard or exit ramp against that risk...");
  mitIn.value = st.mitigation || "";
  mitIn.addEventListener("input", () => {
    st.mitigation = mitIn.value;
    saveStress();
  });
  pmBody.append(pmTa, mitIn);
  pmDet.append(pmSum, pmBody);

  // 10/10/10
  const tenDet = document.createElement("details");
  tenDet.className = "disclosure-card";
  tenDet.open = Boolean(st.ten_days || st.ten_months || st.ten_years);
  const tenSum = document.createElement("summary");
  tenSum.textContent = "10 / 10 / 10 Perspective Check";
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
    const inp = makeInput("text", `How will this choice feel ${lbl.toLowerCase()}?`);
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
  infoDet.className = "disclosure-card";
  infoDet.open = Boolean(st.info_check);
  const infoSum = document.createElement("summary");
  infoSum.textContent = "Bounded 15-Minute Info Check (Stop Research Spirals)";
  const infoBody = document.createElement("div");
  infoBody.className = "disclosure-body";
  const infoIn = makeInput("text", "Is there ONE quick 15-minute fact to verify before committing?");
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
  doneTxt.textContent = "Info check complete — no more research needed";
  doneLbl.append(doneChk, doneTxt);
  infoBody.append(infoIn, doneLbl);
  infoDet.append(infoSum, infoBody);

  stressCard.append(pmDet, tenDet, infoDet);
  container.append(stressCard);
}
