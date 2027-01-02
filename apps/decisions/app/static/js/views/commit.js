/* Decisions — Final Step: Commit, Sealed Decision Record & Guided Premortem */

import { ariaNotify, showToast } from "toolbox-ui";
import { api, draftCommitForDecision, refreshDecisions, setCurrentBundle } from "../api.js";
import {
  addDaysIso,
  formatShortDate,
  makeDisclosureSummary,
  makeForm,
  makeGeneratingCard,
  makeInput,
  makeTextarea,
  setLabelWithRobotIcon,
} from "../dom.js";
import { appHooks, guideKey, REVERSIBILITY_META, runtime, state, stepsForMode } from "../state.js";

export async function flushCommitSafeguards(dec) {
  if (typeof runtime.pendingSafeguardsFlush === "function") {
    await runtime.pendingSafeguardsFlush(dec);
  }
}

const OUTCOME_RATING_LABELS = {
  glad: "Glad I chose it",
  mixed: "Mixed",
  regret: "Would pick differently",
};

const WORRY_OUTCOME_LABELS = {
  no: "Worry didn't happen",
  partly: "Worry partly happened",
  yes: "Worry happened",
};

export function renderCommitStep(container, dec, analysis) {
  const activeOpts = (dec.options || []).filter((o) => o.status === "active");
  const rankMap = new Map((analysis?.rankings || []).map((r) => [r.option_id, r]));

  if (dec.status === "decided" || dec.status === "archived") {
    const isArchived = dec.status === "archived";
    const lockedCard = document.createElement("div");
    lockedCard.className = "card";

    const banner = document.createElement("div");
    banner.className = "locked-banner";

    const bannerHead = document.createElement("div");
    bannerHead.className = "card-head";
    const bh = document.createElement("h3");
    const chosenTitle =
      (dec.options || []).find((o) => o.id === dec.chosen_option_id)?.title || "Decision Recorded";
    bh.textContent = `Decided · ${chosenTitle}`;

    const bannerBadges = document.createElement("div");
    bannerBadges.className = "inline-row";
    const chosenRank = rankMap.get(dec.chosen_option_id);
    if (chosenRank?.weighted_score !== null && chosenRank?.weighted_score !== undefined) {
      const sb = document.createElement("span");
      sb.className = "badge badge-accent num";
      sb.textContent = `${Number(chosenRank.weighted_score).toFixed(1)} / 100`;
      bannerBadges.append(sb);
    }
    if (dec.confidence !== null && dec.confidence !== undefined) {
      const cb = document.createElement("span");
      cb.className = "badge badge-ok num";
      cb.textContent = `Confidence ${dec.confidence} / 5`;
      bannerBadges.append(cb);
    }
    if (isArchived) {
      const ab = document.createElement("span");
      ab.className = "badge";
      ab.textContent = "Archived";
      bannerBadges.append(ab);
    }
    bannerHead.append(bh, bannerBadges);

    const revMeta = REVERSIBILITY_META[dec.reversibility] || REVERSIBILITY_META.two_way;
    const metaBits = [];
    if (dec.decided_at) metaBits.push(`Decided ${formatShortDate(dec.decided_at)}`);
    metaBits.push(revMeta.label);
    if (dec.revisit_date) metaBits.push(`Revisit ${formatShortDate(dec.revisit_date)}`);
    const bp = document.createElement("p");
    bp.className = "tiny";
    bp.textContent = metaBits.join(" · ");
    banner.append(bannerHead, bp);
    lockedCard.append(banner);

    if (dec.first_step) {
      const stepLbl = document.createElement("label");
      stepLbl.className = "checkbox-row card-subtle";
      const chk = makeInput("checkbox");
      chk.setAttribute("role", "switch");
      chk.checked = Boolean(dec.first_step_done);
      chk.addEventListener("change", async () => {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, {
          method: "PATCH",
          body: { first_step_done: chk.checked },
        });
        setCurrentBundle(data.decision, data.analysis);
        appHooks.renderWorkbench();
      });
      const stTxt = document.createElement("span");
      stTxt.textContent = `Next step: ${dec.first_step}`;
      stepLbl.append(chk, stTxt);
      lockedCard.append(stepLbl);
    }

    // Two-column record summary cards (Future-Me Memo + Premortem & Safeguard)
    const stress = dec.stress_test || {};
    const hasStress = Boolean(stress.premortem || stress.mitigation || stress.info_check);
    if (dec.decision_reason || hasStress || dec.pivot_trigger) {
      const metaGrid = document.createElement("div");
      metaGrid.className = "record-meta-grid";

      if (dec.decision_reason || dec.pivot_trigger) {
        const memoCard = document.createElement("div");
        memoCard.className = "card-subtle stack-sm";
        if (dec.decision_reason) {
          const rl = document.createElement("span");
          rl.className = "eyebrow";
          rl.textContent = "Rationale";
          const rp = document.createElement("p");
          rp.className = "tiny";
          rp.textContent = dec.decision_reason;
          memoCard.append(rl, rp);
        }
        if (dec.pivot_trigger) {
          const pMeta = document.createElement("p");
          pMeta.className = "muted tiny";
          pMeta.textContent = `Reconsider trigger: ${dec.pivot_trigger}`;
          memoCard.append(pMeta);
        }
        metaGrid.append(memoCard);
      }

      if (hasStress) {
        const stressCard = document.createElement("div");
        stressCard.className = "card-subtle stack-sm";
        const sl = document.createElement("span");
        sl.className = "eyebrow";
        sl.textContent = "Premortem & Safeguard";
        stressCard.append(sl);
        if (stress.premortem) {
          const p = document.createElement("p");
          p.className = "tiny";
          const strong = document.createElement("strong");
          strong.textContent = "Risk: ";
          p.append(strong, document.createTextNode(stress.premortem));
          stressCard.append(p);
        }
        if (stress.mitigation) {
          const p = document.createElement("p");
          p.className = "tiny";
          const strong = document.createElement("strong");
          strong.textContent = "Guard: ";
          p.append(strong, document.createTextNode(stress.mitigation));
          stressCard.append(p);
        }
        if (stress.info_check) {
          const p = document.createElement("p");
          p.className = "muted tiny";
          p.textContent = `15-min check ${stress.info_check_done ? "[Done]" : "[Open]"}: ${stress.info_check}`;
          stressCard.append(p);
        }
        metaGrid.append(stressCard);
      }

      lockedCard.append(metaGrid);
    }

    // Logged Outcome Check-Ins timeline
    const outcomes = Array.isArray(dec.outcomes) ? dec.outcomes : [];
    if (outcomes.length > 0) {
      const outBox = document.createElement("div");
      outBox.className = "card-subtle stack-sm";
      const ol = document.createElement("span");
      ol.className = "eyebrow";
      ol.textContent = `Logged Outcome Check-Ins (${outcomes.length})`;
      outBox.append(ol);
      for (const o of outcomes) {
        const oRow = document.createElement("div");
        oRow.className = "record-outcome-row";
        const oHead = document.createElement("div");
        oHead.className = "inline-row";
        const dt = document.createElement("strong");
        dt.className = "tiny num";
        dt.textContent = formatShortDate(o.reviewed_at);
        const rb = document.createElement("span");
        rb.className = `badge ${o.outcome_rating === "glad" ? "badge-ok" : o.outcome_rating === "regret" ? "badge-danger" : ""}`;
        rb.textContent = OUTCOME_RATING_LABELS[o.outcome_rating] || o.outcome_rating;
        const wb = document.createElement("span");
        wb.className = `badge ${o.worry_happened === "no" ? "badge-ok" : o.worry_happened === "yes" ? "badge-warm" : ""}`;
        wb.textContent = WORRY_OUTCOME_LABELS[o.worry_happened] || o.worry_happened;
        oHead.append(dt, rb, wb);
        oRow.append(oHead);
        if (o.takeaway) {
          const tp = document.createElement("p");
          tp.className = "muted tiny";
          tp.textContent = o.takeaway;
          oRow.append(tp);
        }
        outBox.append(oRow);
      }
      lockedCard.append(outBox);
    }

    container.append(lockedCard);
    return;
  }

  const isDraftingCommit = state.draftingCommitFor === dec.id;
  const isDecideLoading = dec.mode === "guided" && state.guideLoading.has(guideKey(dec.id, "decide"));

  // Pre-Commit Safeguards auto-save helpers (canonical home for both Guided Step 6 and Manual Step 5)
  let safeguardsDirty = false;
  const stressDraft = { ...dec.stress_test };
  const flushSafeguards = async (targetDec = dec) => {
    if (runtime.safeguardsSaveTimer) {
      clearTimeout(runtime.safeguardsSaveTimer);
      runtime.safeguardsSaveTimer = null;
    }
    if (!safeguardsDirty || (targetDec && targetDec.id !== dec.id)) return;
    safeguardsDirty = false;
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, {
        method: "PATCH",
        body: { stress_test: stressDraft },
      });
      if (state.currentDecision?.id === dec.id) {
        const keepStep = state.currentDecision.current_step;
        setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
      }
    } catch {
      // non-fatal
    }
  };
  runtime.pendingSafeguardsFlush = flushSafeguards;
  const queueSafeguardsSave = () => {
    safeguardsDirty = true;
    dec.stress_test = { ...stressDraft };
    if (runtime.safeguardsSaveTimer) clearTimeout(runtime.safeguardsSaveTimer);
    runtime.safeguardsSaveTimer = window.setTimeout(() => {
      void flushSafeguards(dec);
    }, 450);
  };

  const wireSingleSentenceEnter = (ta) => {
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        if (e.isComposing || e.keyCode === 229) return;
        e.preventDefault();
        ta.blur();
      }
    });
  };

  // Build Pre-Commit Safeguards fields consistently across Guided Step 6 and Manual Step 5
  const buildSafeguardsFields = () => {
    const pmField = document.createElement("div");
    pmField.className = "field";
    const pmId = `safeguard-premortem-${dec.id}`;
    const pmLbl = document.createElement("label");
    pmLbl.htmlFor = pmId;
    pmLbl.textContent = "Premortem · what could go wrong in 6 months?";
    const pmTa = makeTextarea("Most likely way this could fail...", 2, "tb-autogrow commit-reason-input");
    pmTa.id = pmId;
    pmTa.name = "premortem";
    pmTa.value = stressDraft.premortem || "";
    pmTa.addEventListener("input", () => {
      stressDraft.premortem = pmTa.value;
      queueSafeguardsSave();
    });
    pmField.append(pmLbl, pmTa);

    const mitField = document.createElement("div");
    mitField.className = "field";
    const mitId = `safeguard-mitigation-${dec.id}`;
    const mitLbl = document.createElement("label");
    mitLbl.htmlFor = mitId;
    mitLbl.textContent = "Safeguard or exit plan";
    const mitTa = makeTextarea("e.g. 14-day return window or semester checkpoint", 1, "tb-autogrow commit-line-input");
    mitTa.id = mitId;
    mitTa.name = "mitigation";
    mitTa.value = stressDraft.mitigation || "";
    wireSingleSentenceEnter(mitTa);
    mitTa.addEventListener("input", () => {
      stressDraft.mitigation = mitTa.value.replace(/[\r\n]+/g, " ");
      queueSafeguardsSave();
    });
    mitField.append(mitLbl, mitTa);

    const pivField = document.createElement("div");
    pivField.className = "field";
    const pivId = `safeguard-pivot-${dec.id}`;
    const pLbl = document.createElement("label");
    pLbl.htmlFor = pivId;
    pLbl.textContent = "Reconsider trigger";
    const pTa = makeTextarea("e.g. Costs exceed budget or key assumption breaks", 1, "tb-autogrow commit-line-input");
    pTa.id = pivId;
    pTa.name = "pivot_trigger";
    pTa.value = state.commitDraft.pivot_trigger || "";
    wireSingleSentenceEnter(pTa);
    pTa.addEventListener("input", () => {
      state.commitDraft.pivot_trigger = pTa.value.replace(/[\r\n]+/g, " ");
    });
    pivField.append(pLbl, pTa);

    const infoField = document.createElement("div");
    infoField.className = "field";
    const infoId = `safeguard-info-${dec.id}`;
    const infoLbl = document.createElement("label");
    infoLbl.htmlFor = infoId;
    infoLbl.textContent = "15-minute info check";
    const infoTa = makeTextarea("One fact to verify in 15 min", 1, "tb-autogrow commit-line-input");
    infoTa.id = infoId;
    infoTa.name = "info_check";
    infoTa.value = stressDraft.info_check || "";
    wireSingleSentenceEnter(infoTa);
    infoTa.addEventListener("input", () => {
      stressDraft.info_check = infoTa.value.replace(/[\r\n]+/g, " ");
      queueSafeguardsSave();
    });
    const doneLbl = document.createElement("label");
    doneLbl.className = "checkbox-row";
    const doneChk = makeInput("checkbox");
    doneChk.setAttribute("role", "switch");
    doneChk.checked = Boolean(stressDraft.info_check_done);
    doneChk.addEventListener("change", () => {
      stressDraft.info_check_done = doneChk.checked;
      queueSafeguardsSave();
    });
    const doneTxt = document.createElement("span");
    doneTxt.textContent = "Info check complete";
    doneLbl.append(doneChk, doneTxt);
    infoField.append(infoLbl, infoTa, doneLbl);

    return { pmField, mitField, pivField, infoField };
  };

  if (dec.mode === "guided" && !isDecideLoading) {
    const safeguardsCard = document.createElement("div");
    safeguardsCard.className = "card";
    const sHead = document.createElement("div");
    sHead.className = "card-head";
    const sHeadCopy = document.createElement("div");
    const sH3 = document.createElement("h3");
    sH3.textContent = "Pre-Commit Safeguards";
    const sSub = document.createElement("p");
    sSub.className = "muted tiny";
    sSub.textContent = "Optional checks before committing — edit or skip any.";
    sHeadCopy.append(sH3, sSub);
    sHead.append(sHeadCopy);
    safeguardsCard.append(sHead);

    const safeguardsStack = document.createElement("div");
    safeguardsStack.className = "stack-md";
    const { pmField, mitField, pivField, infoField } = buildSafeguardsFields();
    safeguardsStack.append(pmField, mitField, pivField, infoField);
    safeguardsCard.append(safeguardsStack);
    container.append(safeguardsCard);
  } else if (dec.mode !== "guided") {
    const hasSafeguardsContent = Boolean(
      String(stressDraft.premortem || "").trim() ||
        String(stressDraft.mitigation || "").trim() ||
        String(state.commitDraft.pivot_trigger || "").trim() ||
        String(stressDraft.info_check || "").trim(),
    );
    const safeguardsDet = document.createElement("details");
    safeguardsDet.className = "tb-disclosure";
    safeguardsDet.open = hasSafeguardsContent;
    const sum = makeDisclosureSummary("Pre-Commit Safeguards (optional)");
    const body = document.createElement("div");
    body.className = "disclosure-body stack-md";
    const { pmField, mitField, pivField, infoField } = buildSafeguardsFields();
    body.append(pmField, mitField, pivField, infoField);
    safeguardsDet.append(sum, body);
    container.append(safeguardsDet);
  }

  const card = document.createElement("div");
  card.className = "card";
  const cardHead = document.createElement("div");
  cardHead.className = "card-head";
  const headCopy = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = `Step ${stepsForMode(dec.mode).length} · Commit`;
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent = "Record your rationale and next step, then commit.";
  headCopy.append(h3, sub);

  // Contextual header-only AI draft button (Quick/Deep manual-first, or Guided only if choice changed / blank)
  const draftAiBtn = document.createElement("button");
  draftAiBtn.type = "button";
  draftAiBtn.className = "btn btn-ai btn-sm";
  draftAiBtn.addEventListener("click", () => draftCommitForDecision(dec));

  const syncHeaderDraftBtn = () => {
    const choiceSwitched =
      Boolean(state.commitDraftedForOptionId) &&
      state.commitDraft.chosen_option_id !== state.commitDraftedForOptionId;
    const isEmpty = !String(state.commitDraft.decision_reason || "").trim();
    const shouldShow =
      !isDecideLoading && (isEmpty || choiceSwitched || isDraftingCommit);
    draftAiBtn.hidden = !shouldShow;
    draftAiBtn.disabled = isDraftingCommit;
    if (shouldShow) {
      setLabelWithRobotIcon(
        draftAiBtn,
        isDraftingCommit ? "Drafting..." : choiceSwitched ? "Draft for this choice" : "Draft rationale",
      );
    }
  };
  syncHeaderDraftBtn();
  cardHead.append(headCopy, draftAiBtn);
  card.append(cardHead);

  if (isDraftingCommit && !state.commitDraft.decision_reason) {
    card.append(
      makeGeneratingCard(
        "Drafting rationale and next step…",
        "",
      ),
    );
  }

  const form = makeForm("stack-md");

  // Option Choice Cards
  if (activeOpts.length > 0) {
    const optField = document.createElement("div");
    optField.className = "field";
    const ol = document.createElement("span");
    ol.className = "field-label";
    ol.textContent = "Which option are you choosing?";
    const cardsWrap = document.createElement("div");
    cardsWrap.className = "choice-cards";
    for (const opt of activeOpts) {
      const rank = rankMap.get(opt.id);
      const lbl = document.createElement("label");
      const selected = state.commitDraft.chosen_option_id === opt.id;
      lbl.className = `choice-card${selected ? " selected" : ""}`;
      const left = document.createElement("div");
      left.className = "choice-card-left";
      const radio = makeInput("radio");
      radio.name = "chosen_option_id";
      radio.value = opt.id;
      radio.checked = selected;
      radio.addEventListener("change", () => {
        state.commitChosenManually = true;
        state.commitDraft.chosen_option_id = opt.id;
        cardsWrap.querySelectorAll(".choice-card").forEach((c) => c.classList.remove("selected"));
        lbl.classList.add("selected");
        syncHeaderDraftBtn();
      });
      const info = document.createElement("div");
      const t = document.createElement("strong");
      t.textContent = opt.title;
      info.append(t);
      if (opt.summary) {
        const p = document.createElement("p");
        p.className = "muted tiny";
        p.textContent = opt.summary;
        info.append(p);
      }
      left.append(radio, info);

      const badges = document.createElement("div");
      badges.className = "inline-row";
      if (rank?.weighted_score !== null && rank?.weighted_score !== undefined) {
        const b = document.createElement("span");
        b.className = "badge badge-accent num";
        b.textContent = `${rank.weighted_score}/100`;
        badges.append(b);
      }
      if (rank?.dealbreaker_failed) {
        const b = document.createElement("span");
        b.className = "badge badge-danger";
        b.textContent = "Fails Must-Have";
        b.title = "Marked as failing a Must-Have requirement";
        badges.append(b);
      }
      lbl.append(left, badges);
      cardsWrap.append(lbl);
    }
    optField.append(ol, cardsWrap);
    form.append(optField);
  }

  // Rationale (auto-growing textarea)
  const reasonField = document.createElement("div");
  reasonField.className = "field";
  const reasonId = `commit-reason-${dec.id}`;
  const rLbl = document.createElement("label");
  rLbl.htmlFor = reasonId;
  rLbl.textContent = "Rationale";
  const rTa = makeTextarea("Why this option makes sense...", 2, "tb-autogrow commit-reason-input");
  rTa.id = reasonId;
  rTa.name = "decision_reason";
  rTa.value = state.commitDraft.decision_reason || "";
  rTa.addEventListener("input", () => {
    state.commitDraft.decision_reason = rTa.value;
    syncHeaderDraftBtn();
  });
  reasonField.append(rLbl, rTa);

  // Next step (auto-growing textarea so long steps wrap cleanly instead of clipping)
  const stepField = document.createElement("div");
  stepField.className = "field";
  const stepId = `commit-first-step-${dec.id}`;
  const sLbl = document.createElement("label");
  sLbl.htmlFor = stepId;
  sLbl.textContent = "Next step";
  const sTa = makeTextarea("e.g. Email advisor or book visit", 1, "tb-autogrow commit-line-input");
  sTa.id = stepId;
  sTa.name = "first_step";
  sTa.value = state.commitDraft.first_step || "";
  wireSingleSentenceEnter(sTa);
  sTa.addEventListener("input", () => {
    state.commitDraft.first_step = sTa.value.replace(/[\r\n]+/g, " ");
  });
  stepField.append(sLbl, sTa);

  // Confidence (1–5) — feeds Calibration tab
  const confField = document.createElement("div");
  confField.className = "field";
  const cLbl = document.createElement("span");
  cLbl.className = "field-label";
  cLbl.textContent = "Confidence (1–5)";
  const cSeg = document.createElement("div");
  cSeg.className = "tb-segmented tb-segmented-full";
  cSeg.setAttribute("role", "group");
  cSeg.setAttribute("aria-label", "Confidence 1 to 5");
  for (let n = 1; n <= 5; n += 1) {
    const b = document.createElement("button");
    b.type = "button";
    b.setAttribute("aria-pressed", String(Number(state.commitDraft.confidence) === n));
    const sp = document.createElement("span");
    sp.textContent = String(n);
    b.append(sp);
    b.addEventListener("click", () => {
      state.commitDraft.confidence = n;
      cSeg.querySelectorAll("button").forEach((x, i) => x.setAttribute("aria-pressed", String(i + 1 === n)));
    });
    cSeg.append(b);
  }
  confField.append(cLbl, cSeg);

  // Revisit Check-In cadence + inline custom date
  const revField = document.createElement("div");
  revField.className = "field";
  const rvLbl = document.createElement("span");
  rvLbl.className = "field-label";
  rvLbl.textContent = "Revisit check-in";
  const rvSeg = document.createElement("div");
  rvSeg.className = "tb-segmented tb-segmented-full";
  rvSeg.setAttribute("role", "group");
  rvSeg.setAttribute("aria-label", "Revisit cadence");
  const rvCustomRow = document.createElement("div");
  rvCustomRow.className = "revisit-custom-row";
  const rvDateId = `commit-revisit-date-${dec.id}`;
  const rvStatus = document.createElement("label");
  rvStatus.htmlFor = rvDateId;
  rvStatus.className = "muted tiny";
  rvStatus.textContent = state.commitDraft.revisit_date ? "Revisit date" : "No revisit date";

  const rvDate = makeInput("date");
  rvDate.id = rvDateId;
  rvDate.className = "revisit-date-input";
  rvDate.value = state.commitDraft.revisit_date || "";

  /** @type {Array<[string, number]>} */
  const revisitChoices = [
    ["1 week", 7],
    ["1 month", 30],
    ["3 months", 90],
    ["No revisit", 0],
  ];
  const syncRevisitSeg = (iso) => {
    rvSeg.querySelectorAll("button").forEach((btn, idx) => {
      const days = revisitChoices[idx][1];
      const targetIso = days ? addDaysIso(state.today, days) : "";
      btn.setAttribute("aria-pressed", String((iso || "") === targetIso));
    });
  };
  for (const [label, days] of revisitChoices) {
    const qb = document.createElement("button");
    qb.type = "button";
    const targetIso = days ? addDaysIso(state.today, days) : "";
    const isAct = (state.commitDraft.revisit_date || "") === targetIso;
    qb.setAttribute("aria-pressed", String(isAct));
    const sp = document.createElement("span");
    sp.textContent = label;
    qb.append(sp);
    qb.addEventListener("click", () => {
      state.commitDraft.revisit_date = targetIso;
      rvDate.value = targetIso;
      rvStatus.textContent = targetIso ? "Revisit date" : "No revisit date";
      syncRevisitSeg(targetIso);
    });
    rvSeg.append(qb);
  }
  rvDate.addEventListener("input", () => {
    state.commitDraft.revisit_date = rvDate.value;
    rvStatus.textContent = rvDate.value ? "Revisit date" : "No revisit date";
    syncRevisitSeg(rvDate.value);
  });
  rvCustomRow.append(rvStatus, rvDate);
  revField.append(rvLbl, rvSeg, rvCustomRow);

  const submitRow = document.createElement("div");
  submitRow.className = "commit-submit-row";
  const commitBtn = document.createElement("button");
  commitBtn.type = "submit";
  commitBtn.className = "btn btn-primary";
  commitBtn.disabled = isDecideLoading || isDraftingCommit;
  const commitSpan = document.createElement("span");
  commitSpan.textContent = "Commit";
  commitBtn.append(commitSpan);
  submitRow.append(commitBtn);

  form.append(reasonField, stepField, confField, revField, submitRow);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await flushSafeguards(dec);
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/commit`, {
        method: "POST",
        body: {
          chosen_option_id: state.commitDraft.chosen_option_id,
          decision_reason: state.commitDraft.decision_reason,
          first_step: state.commitDraft.first_step,
          pivot_trigger: state.commitDraft.pivot_trigger,
          confidence: state.commitDraft.confidence,
          revisit_date: state.commitDraft.revisit_date,
        },
      });
      setCurrentBundle(data.decision, data.analysis);
      await refreshDecisions();
      appHooks.renderWorkbench();
      ariaNotify("Decision recorded.");
    } catch (err) {
      showToast(err.message || "Could not commit decision.", { tone: "danger" });
    }
  });

  card.append(form);
  container.append(card);
}
