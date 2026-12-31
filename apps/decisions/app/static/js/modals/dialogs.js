/* Decisions — Pairwise Priority Check, Outcome Check-In & New Decision Dialogs */

import { attachAutofillPane, closeDialog, createQueryEpoch, flashAutofilled, openDialog, showToast } from "toolbox-ui";
import { api, refreshDecisions, setCurrentBundle } from "../api.js";
import { $, formatShortDate, setBtnLoading } from "../dom.js";
import { appHooks, state } from "../state.js";

let _extractedGoodEnoughBar = "";
let _newDecisionAutofill = null;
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
  eyebrow.textContent = decidedDate
    ? `What You Recorded on ${decidedDate} (Sealed)`
    : "What You Recorded Then (Sealed)";
  head.append(eyebrow);

  if (confidence !== null && Number.isFinite(confidence)) {
    const confBadge = document.createElement("span");
    confBadge.className = "badge badge-accent num";
    confBadge.textContent = `Confidence ${confidence} / 5`;
    head.append(confBadge);
  }
  capsuleEl.append(head);

  if (chosenTitle || pivot) {
    const grid = document.createElement("div");
    grid.className = "capsule-grid";
    if (chosenTitle) {
      const f = document.createElement("div");
      f.className = "capsule-field";
      const lbl = document.createElement("span");
      lbl.className = "tiny muted";
      lbl.textContent = "Choice made";
      const val = document.createElement("strong");
      val.textContent = chosenTitle;
      f.append(lbl, val);
      grid.append(f);
    }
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
      grid.append(f);
    }
    capsuleEl.append(grid);
  }

  if (reason) {
    if (reason.length > 260) {
      const det = document.createElement("details");
      det.className = "tb-disclosure capsule-memo-disclosure";
      const sum = document.createElement("summary");
      sum.textContent = "Rationale";
      const p = document.createElement("p");
      p.className = "tiny capsule-memo-body";
      p.textContent = reason;
      det.append(sum, p);
      capsuleEl.append(det);
    } else {
      const f = document.createElement("div");
      f.className = "capsule-field";
      const lbl = document.createElement("span");
      lbl.className = "tiny muted";
      lbl.textContent = "Rationale";
      const val = document.createElement("span");
      val.className = "tiny";
      val.textContent = reason;
      f.append(lbl, val);
      capsuleEl.append(f);
    }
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
    capsuleEl.append(worryBox);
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

// ── New Decision Dialog (Manual Start First + 🤖 Autofill) ───────────────────

const MODAL_PACE_HINTS = {
  guided: "6 steps — use Next to draft options, trade-offs, and checks with AI.",
  quick: "3 steps — fast manual compare and commit.",
  deep: "5 steps — full criteria, pairwise weights, and stress test.",
};

export function syncModalPace(mode) {
  const target = ["guided", "quick", "deep"].includes(mode) ? mode : "guided";
  $("new-dec-mode-input").value = target;
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-modal-mode]"))) {
    btn.setAttribute("aria-pressed", String(btn.dataset.modalMode === target));
  }
  const hintEl = $("new-dec-pace-hint");
  if (hintEl) hintEl.textContent = MODAL_PACE_HINTS[target] || "";
}

export function syncModalRev(rev) {
  const target = ["two_way", "costly", "one_way"].includes(rev) ? rev : "two_way";
  $("new-dec-rev-input").value = target;
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-modal-rev]"))) {
    btn.setAttribute("aria-pressed", String(btn.dataset.modalRev === target));
  }
}

export function openNewDecisionDialog({ mode = "manual" } = {}) {
  $("new-decision-modal-form").reset();
  _extractedGoodEnoughBar = "";
  syncModalPace(state.startMode || "guided");
  syncModalRev("two_way");
  const extraDet = $("new-dec-extra");
  if (extraDet) extraDet.open = false;
  _newDecisionAutofill?.reset();
  _newDecisionAutofill?.open({ mode });
}

export function initNewDecisionDialog() {
  const dlg = $("new-decision-dialog");
  if (!dlg) return;

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-modal-mode]"))) {
    btn.addEventListener("click", () => syncModalPace(btn.dataset.modalMode));
  }
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-modal-rev]"))) {
    btn.addEventListener("click", () => syncModalRev(btn.dataset.modalRev));
  }

  _newDecisionAutofill = attachAutofillPane(dlg, {
    endpoint: "/api/decisions/extract",
    mode: "manual",
    onExtracted: (data) => {
      const f = data?.fields || data || {};
      const filled = [];
      let hasExtra = false;
      if (f.title) {
        $("new-dec-title").value = f.title;
        filled.push($("new-dec-title"));
      }
      if (f.mode) syncModalPace(f.mode);
      if (f.reversibility) {
        syncModalRev(f.reversibility);
        if (f.reversibility !== "two_way") hasExtra = true;
      }
      if (f.core_question) {
        $("new-dec-question").value = f.core_question;
        filled.push($("new-dec-question"));
        hasExtra = true;
      }
      if (f.deadline) {
        $("new-dec-deadline").value = f.deadline;
        filled.push($("new-dec-deadline"));
        hasExtra = true;
      }
      _extractedGoodEnoughBar = String(f.good_enough_bar || "").trim();
      if (f.brain_dump) {
        $("new-dec-dump").value = f.brain_dump;
        filled.push($("new-dec-dump"));
        hasExtra = true;
      }
      if (Array.isArray(f.options) && f.options.length > 0) {
        $("new-dec-options").value = f.options
          .map((o) => (typeof o === "string" ? o : o?.title || ""))
          .filter(Boolean)
          .join("\n");
        filled.push($("new-dec-options"));
        hasExtra = true;
      }
      if (Array.isArray(f.criteria) && f.criteria.length > 0) {
        $("new-dec-criteria").value = f.criteria
          .map((c) => (typeof c === "string" ? c : c?.name || ""))
          .filter(Boolean)
          .join("\n");
        filled.push($("new-dec-criteria"));
        hasExtra = true;
      }
      if (Array.isArray(f.parked) && f.parked.length > 0) {
        $("new-dec-parked").value = f.parked
          .map((p) => (typeof p === "string" ? p : p?.text || ""))
          .filter(Boolean)
          .join("\n");
        filled.push($("new-dec-parked"));
        hasExtra = true;
      }
      const extraDet = $("new-dec-extra");
      if (extraDet && hasExtra) extraDet.open = true;
      if (filled.length > 0) flashAutofilled(filled);
      return filled;
    },
  });

  $("new-decision-modal-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const rawTitle = $("new-dec-title").value.trim();
    const extraDump = $("new-dec-dump").value.trim();
    if (!rawTitle && !extraDump) {
      $("new-dec-title").focus();
      showToast("Write a short question or context to begin.");
      return;
    }
    const isLongOrMultiLine = rawTitle.length > 160 || rawTitle.includes("\n");
    const title = isLongOrMultiLine ? "" : rawTitle;
    const dump = isLongOrMultiLine ? [rawTitle, extraDump].filter(Boolean).join("\n\n") : extraDump;
    const splitLines = (raw) =>
      String(raw || "")
        .split(/\r?\n/)
        .map((ln) => ln.trim())
        .filter(Boolean);
    const options = splitLines($("new-dec-options").value).map((t) => ({ title: t }));
    const criteria = splitLines($("new-dec-criteria").value).map((name) => ({ name, weight: 3 }));
    const parked = splitLines($("new-dec-parked").value).map((text) => ({ kind: "worry", text }));

    const createBtn = $("new-decision-create-btn");
    setBtnLoading(createBtn, true);
    try {
      const modeVal = $("new-dec-mode-input").value || state.startMode || "guided";
      const revVal = $("new-dec-rev-input").value || (modeVal === "deep" ? "costly" : "two_way");
      const data = await api("/api/decisions", {
        method: "POST",
        body: {
          title,
          mode: modeVal,
          reversibility: revVal,
          core_question: $("new-dec-question").value.trim(),
          deadline: $("new-dec-deadline").value.trim(),
          good_enough_bar: _extractedGoodEnoughBar,
          brain_dump: dump,
          options,
          criteria,
          parked,
        },
      });
      closeDialog(dlg, "ok");
      setCurrentBundle(data.decision, data.analysis);
      await refreshDecisions();
      appHooks.setActiveTab("work", { skipHash: true });
      appHooks.renderWorkbench();
      appHooks.renderAdvisorQuickChips();
      appHooks.syncUrlHash();
      showToast(`Started "${data.decision.title}"`);
    } catch (err) {
      showToast(err.message || "Could not create decision.");
    } finally {
      setBtnLoading(createBtn, false);
    }
  });
}
