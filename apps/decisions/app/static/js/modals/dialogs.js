/* Decisions — Pairwise Priority Check, Outcome Check-In, New Decision & Item Edit Dialogs */

import { ariaNotify, closeDialog, createQueryEpoch, disableAutofill, openDialog, showToast } from "toolbox-ui";
import { api, refreshDecisions, setCurrentBundle } from "../api.js";
import { $, formatShortDate, makeDisclosureSummary, setBtnLoading } from "../dom.js";
import { appHooks, state } from "../state.js";

const _outcomeCapsuleEpoch = createQueryEpoch();

// ── Pairwise Priority Check Dialog ───────────────────────────────────────────

export function openPairwiseDialog(dec, { advanceToStep = null } = {}) {
  const criteria = dec.criteria || [];
  if (criteria.length < 2) return;
  const pairs = [];
  for (let i = 0; i < criteria.length; i += 1) {
    for (let j = i + 1; j < criteria.length; j += 1) {
      pairs.push({ a: criteria[i], b: criteria[j], winner: "" });
    }
  }
  state.pairwise = { decisionId: dec.id, pairs, index: 0, advanceToStep };
  renderPairwiseStep();
  openDialog($("pairwise-dialog"), { initialFocus: "#pairwise-cancel-btn" });
}

export function renderPairwiseStep() {
  const pw = state.pairwise;
  if (!pw) return;
  const body = $("pairwise-body");
  body.replaceChildren();
  const total = pw.pairs.length;
  const done = pw.index >= total;

  $("pairwise-back-btn").hidden = pw.index === 0;
  $("pairwise-apply-btn").hidden = !done;

  if (done) {
    $("pairwise-progress").textContent = "All pairs compared. Ready to apply weights.";
    const p = document.createElement("p");
    p.textContent = "Apply weights to update your 1–5 priority scores.";
    body.append(p);
    return;
  }

  const pair = pw.pairs[pw.index];
  $("pairwise-progress").textContent = `Comparison ${pw.index + 1} of ${total}`;

  const prompt = document.createElement("p");
  prompt.textContent = "If you had to give up a little of one to protect the other, which matters more?";
  body.append(prompt);

  const grid = document.createElement("div");
  grid.className = "pairwise-grid";

  const pick = (winnerId) => {
    pair.winner = winnerId;
    pw.index += 1;
    renderPairwiseStep();
  };

  for (const crit of [pair.a, pair.b]) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `pairwise-choice${pair.winner === crit.id ? " selected" : ""}`;
    const name = document.createElement("strong");
    name.textContent = crit.name;
    btn.append(name);
    if (crit.description) {
      const desc = document.createElement("span");
      desc.className = "muted tiny";
      desc.textContent = crit.description;
      btn.append(desc);
    }
    btn.addEventListener("click", () => pick(crit.id));
    grid.append(btn);
  }
  body.append(grid);

  const tieWrap = document.createElement("div");
  tieWrap.style.marginTop = "0.75rem";
  tieWrap.style.textAlign = "center";
  const tieBtn = document.createElement("button");
  tieBtn.type = "button";
  tieBtn.className = "btn btn-ghost btn-sm";
  tieBtn.textContent = "About Equal";
  tieBtn.addEventListener("click", () => pick("tie"));
  tieWrap.append(tieBtn);
  body.append(tieWrap);
}

// ── Outcome Check-In Dialog (with Sealed Time-Capsule Context) ───────────────

/**
 * Render the read-only sealed Time-Capsule panel inside `#outcome-dialog`.
 * @param {any} dec
 */
export function renderOutcomeCapsule(dec) {
  const capsuleEl = $("outcome-capsule");
  if (!capsuleEl) return;
  capsuleEl.replaceChildren();
  if (!dec) {
    capsuleEl.hidden = true;
    return;
  }

  const chosenTitle =
    (Array.isArray(dec.options)
      ? dec.options.find((o) => o.id === dec.chosen_option_id)?.title
      : "") ||
    dec.chosen_option_title ||
    "";
  const reason = String(dec.decision_reason || "").trim();
  const pivot = String(dec.pivot_trigger || "").trim();
  const confidence = dec.confidence !== null && dec.confidence !== undefined ? Number(dec.confidence) : null;
  const stress = dec.stress_test || {};
  const premortem = String(stress.premortem || "").trim();
  const parked = Array.isArray(dec.parked) ? dec.parked : [];
  const openWorries = parked.filter((p) => !p.resolved && p.kind === "worry");
  const fallbackWorries = openWorries.length > 0 ? openWorries : parked.filter((p) => !p.resolved);
  const allWorries = fallbackWorries.length > 0 ? fallbackWorries : parked;
  const primaryWorry = premortem || (allWorries[0]?.text ? String(allWorries[0].text).trim() : "");
  const extraWorries = premortem
    ? allWorries.slice(0, 2).map((p) => String(p.text || "").trim()).filter(Boolean)
    : allWorries.slice(1, 3).map((p) => String(p.text || "").trim()).filter(Boolean);

  if (!chosenTitle && !reason && !pivot && confidence === null && !primaryWorry) {
    capsuleEl.hidden = true;
    return;
  }

  capsuleEl.hidden = false;

  const head = document.createElement("div");
  head.className = "capsule-head";
  const eyebrow = document.createElement("span");
  eyebrow.className = "eyebrow capsule-eyebrow";
  const decidedDate = formatShortDate(dec.decided_at);
  eyebrow.textContent = decidedDate ? `Sealed ${decidedDate}` : "Sealed record";
  head.append(eyebrow);

  if (confidence !== null && Number.isFinite(confidence)) {
    const confBadge = document.createElement("span");
    confBadge.className = "badge badge-accent num";
    confBadge.textContent = `Confidence ${confidence} / 5`;
    head.append(confBadge);
  }
  capsuleEl.append(head);

  if (chosenTitle) {
    const choiceEl = document.createElement("p");
    choiceEl.className = "capsule-choice";
    choiceEl.textContent = chosenTitle;
    capsuleEl.append(choiceEl);
  }

  const inlineReason = reason && reason.length <= 180 ? reason : "";
  const deferredReason = reason && reason.length > 180 ? reason : "";
  if (inlineReason) {
    const ratEl = document.createElement("p");
    ratEl.className = "capsule-details muted tiny";
    ratEl.textContent = inlineReason;
    capsuleEl.append(ratEl);
  }

  const hasSecondary = Boolean(pivot || deferredReason || primaryWorry);
  if (hasSecondary) {
    const isNarrow = Boolean(window.matchMedia?.("(max-width: 560px)")?.matches);
    const det = document.createElement("details");
    det.className = "tb-disclosure capsule-more-disclosure";
    det.open = !isNarrow;
    const summaryLabel = pivot
      ? "Reconsider trigger & notes"
      : primaryWorry
        ? "Main worry & notes"
        : "Recorded rationale";
    const sum = makeDisclosureSummary(summaryLabel);
    const secBody = document.createElement("div");
    secBody.className = "capsule-more-body stack-sm";

    if (pivot) {
      const f = document.createElement("div");
      f.className = "capsule-field";
      const lbl = document.createElement("span");
      lbl.className = "tiny muted";
      lbl.textContent = "Reconsider trigger";
      const val = document.createElement("span");
      val.className = "tiny";
      val.textContent = pivot;
      f.append(lbl, val);
      secBody.append(f);
    }

    if (deferredReason) {
      const f = document.createElement("div");
      f.className = "capsule-field";
      const lbl = document.createElement("span");
      lbl.className = "tiny muted";
      lbl.textContent = "Rationale";
      const val = document.createElement("span");
      val.className = "tiny";
      val.textContent = deferredReason;
      f.append(lbl, val);
      secBody.append(f);
    }

    if (primaryWorry) {
      const worryBox = document.createElement("div");
      worryBox.className = "capsule-worry";
      const strong = document.createElement("strong");
      strong.textContent = "Main worry recorded then: ";
      worryBox.append(strong, document.createTextNode(primaryWorry));
      if (extraWorries.length > 0) {
        const more = document.createElement("p");
        more.className = "muted tiny capsule-extra-worries";
        more.textContent = `Also parked: ${extraWorries.join(" · ")}`;
        worryBox.append(more);
      }
      secBody.append(worryBox);
    }

    det.append(sum, secBody);
    capsuleEl.append(det);
  }
}

export function openOutcomeDialog(dec) {
  const token = _outcomeCapsuleEpoch.next();
  $("outcome-decision-id").value = dec.id;
  const decidedDate = formatShortDate(dec.decided_at);
  $("outcome-decision-subtitle").textContent = decidedDate
    ? `${dec.title} · Decided ${decidedDate}`
    : dec.title;
  $("outcome-takeaway").value = "";
  for (const b of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-outcome-rating]"))) {
    b.setAttribute("aria-pressed", String(b.dataset.outcomeRating === "glad"));
  }
  for (const b of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-worry-happened]"))) {
    b.setAttribute("aria-pressed", String(b.dataset.worryHappened === "no"));
  }

  const cachedFull = state.currentDecision?.id === dec.id ? state.currentDecision : null;
  const initialSource = cachedFull || dec;
  renderOutcomeCapsule(initialSource);

  const dlg = $("outcome-dialog");
  openDialog(dlg, { initialFocus: "#outcome-cancel-btn" });

  // Hydrate full bundle (including parked worries & options) when opened from Decisions List / Calibration
  if (!Array.isArray(initialSource.parked)) {
    api(`/api/decisions/${encodeURIComponent(dec.id)}`)
      .then((data) => {
        if (!token.isCurrent() || !dlg?.open) return;
        if (data?.decision) {
          renderOutcomeCapsule(data.decision);
        }
      })
      .catch(() => {
        // Keep partial summary capsule cleanly without disrupting check-in
      });
  }
}

export function invalidateOutcomeCapsule() {
  _outcomeCapsuleEpoch.next();
}

// ── New Decision Dialog ──────────────────────────────────────────────────────

const MODAL_PACE_HINTS = {
  guided: "6 steps — inline AI guide drafts options, trade-offs, and checks.",
  manual: "5 steps — define options, priorities, scores, and commit yourself.",
};

export function syncModalPace(mode) {
  const target = mode === "manual" ? "manual" : "guided";
  $("new-dec-mode-input").value = target;
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-modal-mode]"))) {
    btn.setAttribute("aria-pressed", String(btn.dataset.modalMode === target));
  }
  const hintEl = $("new-dec-pace-hint");
  if (hintEl) hintEl.textContent = MODAL_PACE_HINTS[target] || "";
}

export function openNewDecisionDialog() {
  $("new-decision-modal-form").reset();
  syncModalPace(state.startMode || "guided");
  openDialog($("new-decision-dialog"), { initialFocus: "#new-dec-title" });
}

export function initNewDecisionDialog() {
  const dlg = $("new-decision-dialog");
  if (!dlg) return;

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-modal-mode]"))) {
    btn.addEventListener("click", () => syncModalPace(btn.dataset.modalMode));
  }

  const titleTa = $("new-dec-title");
  titleTa?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      $("new-decision-modal-form").requestSubmit();
    }
  });

  $("new-decision-modal-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const rawTitle = $("new-dec-title").value.replace(/[\r\n]+/g, " ").replace(/\s{2,}/g, " ").trim();
    if (!rawTitle) {
      $("new-dec-title").focus();
      showToast("Write the decision to begin.", { tone: "warm" });
      return;
    }

    const createBtn = $("new-decision-create-btn");
    setBtnLoading(createBtn, true);
    try {
      const modeVal = $("new-dec-mode-input").value || state.startMode || "guided";
      const data = await api("/api/decisions", {
        method: "POST",
        body: {
          title: rawTitle,
          mode: modeVal,
          reversibility: "two_way",
        },
      });
      closeDialog(dlg, "ok");
      setCurrentBundle(data.decision, data.analysis);
      await refreshDecisions();
      appHooks.setActiveTab("work", { skipHash: true });
      appHooks.renderWorkbench();
      appHooks.renderAdvisorQuickChips();
      appHooks.syncUrlHash();
      ariaNotify(`Started "${data.decision.title}"`);
    } catch (err) {
      showToast(err.message || "Could not create decision.", { tone: "danger" });
    } finally {
      setBtnLoading(createBtn, false);
    }
  });
}

// ── Edit Option / Priority Modal Dialog ──────────────────────────────────────

/** @type {{ kind: "option" | "criterion", decId: string, itemId: string } | null} */
let _itemEditTarget = null;

export function closeItemEditDialog() {
  _itemEditTarget = null;
  const dlg = /** @type {HTMLDialogElement | null} */ ($("item-edit-dialog"));
  if (dlg?.open) closeDialog(dlg);
}

/**
 * Open the Edit Modal for an Option or Priority/Criterion.
 * @param {"option" | "criterion"} kind
 * @param {any} dec
 * @param {any} item
 */
function openItemEditDialog(kind, dec, item) {
  const dlg = /** @type {HTMLDialogElement | null} */ ($("item-edit-dialog"));
  const titleEl = $("item-edit-dialog-title");
  const titleIn = /** @type {HTMLInputElement | null} */ ($("item-edit-title-input"));
  const descIn = /** @type {HTMLTextAreaElement | null} */ ($("item-edit-desc-input"));
  const saveBtn = $("item-edit-save-btn");
  if (!dlg || !titleIn || !descIn || !dec || !item) return;

  _itemEditTarget = { kind, decId: dec.id, itemId: item.id };
  setBtnLoading(saveBtn, false);
  disableAutofill(titleIn);
  disableAutofill(descIn);

  if (kind === "option") {
    if (titleEl) titleEl.textContent = "Edit Option";
    titleIn.placeholder = "Option title";
    titleIn.value = String(item.title || "");
    descIn.placeholder = "Brief summary or note";
    descIn.value = String(item.summary || "");
  } else {
    if (titleEl) titleEl.textContent = "Edit Priority";
    titleIn.placeholder = "Priority name";
    titleIn.value = String(item.name || "");
    descIn.placeholder = "What this priority means";
    descIn.value = String(item.description || "");
  }

  openDialog(dlg, { initialFocus: "#item-edit-title-input" });
}

/**
 * @param {any} dec
 * @param {any} opt
 */
export function openOptionEditDialog(dec, opt) {
  openItemEditDialog("option", dec, opt);
}

/**
 * @param {any} dec
 * @param {any} crit
 */
export function openCriterionEditDialog(dec, crit) {
  openItemEditDialog("criterion", dec, crit);
}

export function initItemEditDialog() {
  const dlg = /** @type {HTMLDialogElement | null} */ ($("item-edit-dialog"));
  const form = /** @type {HTMLFormElement | null} */ ($("item-edit-form"));
  const titleIn = /** @type {HTMLInputElement | null} */ ($("item-edit-title-input"));
  const descIn = /** @type {HTMLTextAreaElement | null} */ ($("item-edit-desc-input"));
  const saveBtn = $("item-edit-save-btn");
  if (!dlg || !form || !titleIn || !descIn) return;

  disableAutofill(titleIn);
  disableAutofill(descIn);

  dlg.addEventListener("close", () => {
    _itemEditTarget = null;
    setBtnLoading(saveBtn, false);
  });

  descIn.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      form.requestSubmit();
    }
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const target = _itemEditTarget;
    if (!target) return;

    const nextTitle = titleIn.value.trim();
    const nextDesc = descIn.value.trim();
    if (!nextTitle) {
      titleIn.focus();
      showToast(target.kind === "option" ? "Enter an option title." : "Enter a priority title.", {
        tone: "warm",
      });
      return;
    }

    setBtnLoading(saveBtn, true);
    try {
      const path =
        target.kind === "option"
          ? `/api/decisions/${encodeURIComponent(target.decId)}/options/${encodeURIComponent(target.itemId)}`
          : `/api/decisions/${encodeURIComponent(target.decId)}/criteria/${encodeURIComponent(target.itemId)}`;
      const body =
        target.kind === "option"
          ? { title: nextTitle, summary: nextDesc }
          : { name: nextTitle, description: nextDesc };
      const data = await api(path, { method: "PATCH", body });
      if (target.kind === "criterion") {
        state.criterionClarify.delete(target.itemId);
      }
      if (state.currentDecision?.id === target.decId) {
        const keepStep = state.currentDecision.current_step;
        setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
      }
      closeDialog(dlg, "ok");
      appHooks.renderWorkbench();
      ariaNotify(target.kind === "option" ? "Option updated." : "Priority updated.");
    } catch (err) {
      showToast(err.message || (target.kind === "option" ? "Could not update option." : "Could not update priority."), {
        tone: "danger",
      });
    } finally {
      setBtnLoading(saveBtn, false);
    }
  });
}
