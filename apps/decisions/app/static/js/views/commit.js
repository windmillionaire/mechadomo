/* Decisions — Final Step: Commit, Sealed Decision Record & Guided Premortem */

import { openShareModal, showToast, tbIcon } from "toolbox-ui";
import { api, draftCommitForDecision, refreshDecisions, setCurrentBundle } from "../api.js";
import {
  addDaysIso,
  formatShortDate,
  makeForm,
  makeGeneratingCard,
  makeInput,
  makeTextarea,
  setLabelWithRobotIcon,
} from "../dom.js";
import { openOutcomeDialog } from "../modals/dialogs.js";
import { appHooks, REVERSIBILITY_META, state, stepsForMode } from "../state.js";
import { printDecisionRecord } from "./print_record.js";

let _guidedStressTimer = null;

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
      (dec.options || []).find((o) => o.id === dec.chosen_option_id)?.title || "Decision Committed";
    bh.textContent = `Loop Closed · ${chosenTitle}`;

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
    if (dec.revisit_date) metaBits.push(`Revisit ${dec.revisit_date}`);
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
      stTxt.textContent = `First tiny step: ${dec.first_step}`;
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
          rl.textContent = "Future-Me Memo";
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

    const actions = document.createElement("div");
    actions.className = "action-row no-print";

    const checkInBtn = document.createElement("button");
    checkInBtn.type = "button";
    checkInBtn.className = "btn btn-primary";
    const ciSpan = document.createElement("span");
    ciSpan.textContent = "Log 30-Second Outcome Check-In";
    checkInBtn.append(ciSpan);
    checkInBtn.addEventListener("click", () => openOutcomeDialog(dec));

    const printBtn = document.createElement("button");
    printBtn.type = "button";
    printBtn.className = "btn btn-secondary";
    const prSpan = document.createElement("span");
    prSpan.textContent = "Print Record";
    printBtn.append(prSpan);
    printBtn.addEventListener("click", () => printDecisionRecord(dec, analysis));

    actions.append(checkInBtn, printBtn);

    if (state.capabilities?.share_enabled) {
      const shareBtn = document.createElement("button");
      shareBtn.type = "button";
      shareBtn.className = "btn btn-secondary";
      const shSpan = document.createElement("span");
      shSpan.textContent = "Share Brief";
      shareBtn.append(tbIcon("share", "sm"), shSpan);
      shareBtn.addEventListener("click", () => {
        void openShareModal({
          itemType: "decision",
          itemId: dec.id,
          itemTitle: dec.title,
          itemSubtitle: dec.core_question && dec.core_question !== dec.title ? dec.core_question : "",
          apiFetch: api,
        });
      });
      actions.append(shareBtn);
    }

    const archiveBtn = document.createElement("button");
    archiveBtn.type = "button";
    archiveBtn.className = "btn btn-secondary";
    const arSpan = document.createElement("span");
    arSpan.textContent = isArchived ? "Unarchive" : "Archive";
    archiveBtn.append(arSpan);
    archiveBtn.addEventListener("click", async () => {
      archiveBtn.disabled = true;
      const nextStatus = isArchived ? "decided" : "archived";
      try {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, {
          method: "PATCH",
          body: { status: nextStatus },
        });
        setCurrentBundle(data.decision, data.analysis);
        await refreshDecisions();
        appHooks.renderWorkbench();
        showToast(isArchived ? "Decision restored to Decided." : "Decision archived.");
      } catch (err) {
        archiveBtn.disabled = false;
        showToast(err.message || "Could not update archive status.");
      }
    });

    const reopenBtn = document.createElement("button");
    reopenBtn.type = "button";
    reopenBtn.className = "btn btn-ghost";
    const reSpan = document.createElement("span");
    reSpan.textContent = "Reopen & Adjust";
    reopenBtn.append(reSpan);
    reopenBtn.addEventListener("click", async () => {
      state.commitChosenManually = false;
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/reopen`, { method: "POST" });
      setCurrentBundle(data.decision, data.analysis);
      await refreshDecisions();
      appHooks.renderWorkbench();
    });

    actions.append(archiveBtn, reopenBtn);
    lockedCard.append(actions);
    container.append(lockedCard);
    return;
  }

  const isDraftingCommit = state.draftingCommitFor === dec.id;
  if (
    dec.mode === "guided" &&
    activeOpts.length > 0 &&
    !state.commitDraft.decision_reason &&
    !state.commitDraft.first_step &&
    !isDraftingCommit &&
    !state.autoGenCommitTried.has(dec.id)
  ) {
    window.queueMicrotask(() => draftCommitForDecision(dec, { silent: true }));
  }

  const card = document.createElement("div");
  card.className = "card";
  const h3 = document.createElement("h3");
  h3.textContent = `Step ${stepsForMode(dec.mode).length} · Commit & Close the Loop`;
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent =
    dec.mode === "guided"
      ? "Review the summary and first step, then commit."
      : "Record your rationale and first step, then commit.";
  card.append(h3, sub);

  if (isDraftingCommit && !state.commitDraft.decision_reason) {
    card.append(
      makeGeneratingCard(
        "Drafting your closing memo & tiny first step…",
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

  // 1-sentence reason
  const reasonField = document.createElement("div");
  reasonField.className = "field";
  const rLbl = document.createElement("label");
  rLbl.textContent = "Future-Me Memo (1–2 sentences: why this choice makes sense right now)";
  const rTa = makeTextarea("I'm choosing this because...", 2);
  rTa.value = state.commitDraft.decision_reason || "";
  rTa.addEventListener("input", () => {
    state.commitDraft.decision_reason = rTa.value;
  });
  reasonField.append(rLbl, rTa);

  // First tiny step
  const stepField = document.createElement("div");
  stepField.className = "field";
  const sLbl = document.createElement("label");
  sLbl.textContent = "One tiny first step (under 10 minutes)";
  const sIn = makeInput("text", "e.g. Email advisor or book visit");
  sIn.value = state.commitDraft.first_step || "";
  sIn.addEventListener("input", () => {
    state.commitDraft.first_step = sIn.value;
  });
  stepField.append(sLbl, sIn);

  // Quick 1-tap Revisit Check-In chips
  const revField = document.createElement("div");
  revField.className = "field";
  const rvLbl = document.createElement("span");
  rvLbl.className = "field-label";
  rvLbl.textContent = "Check back in (stop overthinking until then)";
  const rvSeg = document.createElement("div");
  rvSeg.className = "tb-segmented tb-segmented-full";
  rvSeg.setAttribute("role", "group");
  rvSeg.setAttribute("aria-label", "Revisit cadence");
  const rvStatus = document.createElement("span");
  rvStatus.className = "muted tiny";
  rvStatus.textContent = state.commitDraft.revisit_date ? `Revisit date: ${state.commitDraft.revisit_date}` : "No revisit date set";

  // Custom date input declared before quick-chip listener references it
  const rvDate = makeInput("date");
  rvDate.value = state.commitDraft.revisit_date || "";

  /** @type {Array<[string, number]>} */
  const revisitChoices = [
    ["1 week", 7],
    ["1 month", 30],
    ["3 months", 90],
    ["No revisit", 0],
  ];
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
      rvStatus.textContent = targetIso ? `Revisit date: ${targetIso}` : "No revisit date set";
      rvSeg.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x === qb)));
    });
    rvSeg.append(qb);
  }
  revField.append(rvLbl, rvSeg, rvStatus);

  // Optional collapsed safety net (pivot trigger, confidence, custom date)
  const optDetails = document.createElement("details");
  optDetails.className = "tb-disclosure";
  const optSum = document.createElement("summary");
  optSum.textContent = "Optional · reconsider trigger, confidence & exact date";
  const optBody = document.createElement("div");
  optBody.className = "disclosure-body";

  const pivField = document.createElement("div");
  pivField.className = "field";
  const pLbl = document.createElement("label");
  pLbl.textContent = "I'll reconsider if…";
  const pIn = makeInput("text", "e.g. Costs exceed budget");
  pIn.value = state.commitDraft.pivot_trigger || "";
  pIn.addEventListener("input", () => {
    state.commitDraft.pivot_trigger = pIn.value;
  });
  pivField.append(pLbl, pIn);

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

  const customDateField = document.createElement("div");
  customDateField.className = "field";
  const cdLbl = document.createElement("label");
  cdLbl.textContent = "Custom revisit date";
  rvDate.addEventListener("input", () => {
    state.commitDraft.revisit_date = rvDate.value;
    rvStatus.textContent = rvDate.value ? `Revisit date: ${rvDate.value}` : "No revisit date set";
  });
  customDateField.append(cdLbl, rvDate);

  optBody.append(pivField, confField, customDateField);
  optDetails.append(optSum, optBody);

  // Collapsed-by-default Premortem / 15-min Info Check in Guided mode (parity with Deep mode)
  /** @type {HTMLDetailsElement | null} */
  let guidedStressDet = null;
  let guidedStressDirty = false;
  const guidedStress = { ...dec.stress_test };
  const flushGuidedStress = async () => {
    if (_guidedStressTimer) {
      clearTimeout(_guidedStressTimer);
      _guidedStressTimer = null;
    }
    if (!guidedStressDirty) return;
    guidedStressDirty = false;
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, {
        method: "PATCH",
        body: { stress_test: guidedStress },
      });
      if (state.currentDecision?.id === dec.id) {
        const keepStep = state.currentDecision.current_step;
        setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
      }
    } catch {
      // non-fatal
    }
  };
  const queueGuidedStressSave = () => {
    guidedStressDirty = true;
    dec.stress_test = { ...guidedStress };
    if (_guidedStressTimer) clearTimeout(_guidedStressTimer);
    _guidedStressTimer = window.setTimeout(() => {
      flushGuidedStress();
    }, 450);
  };

  if (dec.mode === "guided") {
    guidedStressDet = document.createElement("details");
    guidedStressDet.className = "tb-disclosure";
    const sSum = document.createElement("summary");
    sSum.textContent = "Optional stress-test · premortem & 15-min info check";
    const sBody = document.createElement("div");
    sBody.className = "disclosure-body";

    const pmField = document.createElement("div");
    pmField.className = "field";
    const pmLbl = document.createElement("label");
    pmLbl.textContent = "Premortem · if this goes poorly in 6 months, why?";
    const pmTa = makeTextarea("Most likely way this could fail...", 2);
    pmTa.value = guidedStress.premortem || "";
    pmTa.addEventListener("input", () => {
      guidedStress.premortem = pmTa.value;
      queueGuidedStressSave();
    });
    pmField.append(pmLbl, pmTa);

    const mitField = document.createElement("div");
    mitField.className = "field";
    const mitLbl = document.createElement("label");
    mitLbl.textContent = "Safeguard or exit plan";
    const mitIn = makeInput("text", "e.g. 14-day return window");
    mitIn.value = guidedStress.mitigation || "";
    mitIn.addEventListener("input", () => {
      guidedStress.mitigation = mitIn.value;
      queueGuidedStressSave();
    });
    mitField.append(mitLbl, mitIn);

    const infoField = document.createElement("div");
    infoField.className = "field";
    const infoLbl = document.createElement("label");
    infoLbl.textContent = "Bounded 15-minute info check";
    const infoIn = makeInput("text", "One fact to verify in 15 min");
    infoIn.value = guidedStress.info_check || "";
    infoIn.addEventListener("input", () => {
      guidedStress.info_check = infoIn.value;
      queueGuidedStressSave();
    });
    const doneLbl = document.createElement("label");
    doneLbl.className = "checkbox-row";
    const doneChk = makeInput("checkbox");
    doneChk.setAttribute("role", "switch");
    doneChk.checked = Boolean(guidedStress.info_check_done);
    doneChk.addEventListener("change", () => {
      guidedStress.info_check_done = doneChk.checked;
      queueGuidedStressSave();
    });
    const doneTxt = document.createElement("span");
    doneTxt.textContent = "Info check complete";
    doneLbl.append(doneChk, doneTxt);
    infoField.append(infoLbl, infoIn, doneLbl);

    sBody.append(pmField, mitField, infoField);
    guidedStressDet.append(sSum, sBody);
  }

  const submitRow = document.createElement("div");
  submitRow.className = "action-row";
  const commitBtn = document.createElement("button");
  commitBtn.type = "submit";
  commitBtn.className = "btn btn-primary";
  const commitSpan = document.createElement("span");
  commitSpan.textContent = "Commit & Close Loop";
  commitBtn.append(commitSpan);
  const draftAiBtn = document.createElement("button");
  draftAiBtn.type = "button";
  draftAiBtn.className = "btn btn-ai";
  draftAiBtn.disabled = isDraftingCommit;
  setLabelWithRobotIcon(
    draftAiBtn,
    isDraftingCommit
      ? "Drafting..."
      : state.commitDraft.decision_reason
        ? "Re-draft Summary"
        : "Draft Summary",
  );
  draftAiBtn.addEventListener("click", () => draftCommitForDecision(dec));
  submitRow.append(commitBtn, draftAiBtn);

  if (guidedStressDet) {
    form.append(reasonField, stepField, revField, optDetails, guidedStressDet, submitRow);
  } else {
    form.append(reasonField, stepField, revField, optDetails, submitRow);
  }
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await flushGuidedStress();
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
      showToast("Decision committed. Loop closed.");
    } catch (err) {
      showToast(err.message || "Could not commit decision.");
    }
  });

  card.append(form);
  container.append(card);
}
