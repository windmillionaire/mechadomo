/* Decisions — Final Step: Commit & Close the Loop View */

import { showToast } from "toolbox-ui";
import { api, draftCommitForDecision, refreshDecisions, setCurrentBundle } from "../api.js";
import {
  addDaysIso,
  makeForm,
  makeGeneratingCard,
  makeInput,
  makeTextarea,
  setLabelWithRobotIcon,
} from "../dom.js";
import { openOutcomeDialog } from "../modals/dialogs.js";
import { appHooks, state, stepsForMode } from "../state.js";

export function renderCommitStep(container, dec, analysis) {
  const activeOpts = (dec.options || []).filter((o) => o.status === "active");
  const rankMap = new Map((analysis?.rankings || []).map((r) => [r.option_id, r]));

  if (dec.status === "decided") {
    const lockedCard = document.createElement("div");
    lockedCard.className = "card";
    const banner = document.createElement("div");
    banner.className = "locked-banner";
    const bh = document.createElement("h3");
    const chosenTitle =
      (dec.options || []).find((o) => o.id === dec.chosen_option_id)?.title || "Decision Committed";
    bh.textContent = `Loop Closed · ${chosenTitle}`;
    const bp = document.createElement("p");
    bp.textContent = dec.revisit_date
      ? `You've decided. You have explicit permission to stop re-running this in your head until ${dec.revisit_date}.`
      : "You've decided. You have explicit permission to stop re-running this in your head.";
    banner.append(bh, bp);
    lockedCard.append(banner);

    if (dec.decision_reason) {
      const rBox = document.createElement("div");
      rBox.className = "stack-sm";
      const rl = document.createElement("span");
      rl.className = "eyebrow";
      rl.textContent = "Future-Me Memo (Why I Chose This)";
      const rp = document.createElement("p");
      rp.textContent = dec.decision_reason;
      rBox.append(rl, rp);
      lockedCard.append(rBox);
    }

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

    if (dec.pivot_trigger) {
      const pMeta = document.createElement("p");
      pMeta.className = "muted tiny";
      pMeta.textContent = `Reconsider trigger: ${dec.pivot_trigger}`;
      lockedCard.append(pMeta);
    }

    const actions = document.createElement("div");
    actions.className = "action-row no-print";
    const checkInBtn = document.createElement("button");
    checkInBtn.type = "button";
    checkInBtn.className = "btn btn-primary";
    checkInBtn.textContent = "Log 30-Second Outcome Check-In";
    checkInBtn.addEventListener("click", () => openOutcomeDialog(dec));

    const reopenBtn = document.createElement("button");
    reopenBtn.type = "button";
    reopenBtn.className = "btn btn-secondary";
    reopenBtn.textContent = "Reopen & Adjust";
    reopenBtn.addEventListener("click", async () => {
      state.commitChosenManually = false;
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/reopen`, { method: "POST" });
      setCurrentBundle(data.decision, data.analysis);
      await refreshDecisions();
      appHooks.renderWorkbench();
    });
    actions.append(checkInBtn, reopenBtn);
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
      ? "Edit the drafted summary and tiny first step below, then lock it in so your brain can let go."
      : "Jot down your reason and tiny first step (or click Draft Summary), then lock it in so your brain can let go.";
  card.append(h3, sub);

  if (isDraftingCommit && !state.commitDraft.decision_reason) {
    card.append(
      makeGeneratingCard(
        "Drafting your closing memo & tiny first step…",
        "You'll be able to edit or replace anything before committing.",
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
  const sIn = makeInput("text", "e.g. Email the admissions advisor or schedule a visit");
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
  optDetails.className = "disclosure-card";
  const optSum = document.createElement("summary");
  optSum.textContent = "Optional · reconsider trigger, confidence & exact date";
  const optBody = document.createElement("div");
  optBody.className = "disclosure-body";

  const pivField = document.createElement("div");
  pivField.className = "field";
  const pLbl = document.createElement("label");
  pLbl.textContent = "I'll reconsider if…";
  const pIn = makeInput("text", "e.g. If financial aid falls short or I dread it after a month");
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

  const submitRow = document.createElement("div");
  submitRow.className = "action-row";
  const commitBtn = document.createElement("button");
  commitBtn.type = "submit";
  commitBtn.className = "btn btn-primary";
  commitBtn.textContent = "Commit & Close Loop";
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

  form.append(reasonField, stepField, revField, optDetails, submitRow);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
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
