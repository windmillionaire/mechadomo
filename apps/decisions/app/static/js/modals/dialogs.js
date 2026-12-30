/* Decisions — Pairwise Priority Check, Outcome Check-In & New Decision Dialogs */

import { attachAutofillPane, closeDialog, flashAutofilled, openDialog, showToast } from "toolbox-ui";
import { api, refreshDecisions, setCurrentBundle } from "../api.js";
import { $, setBtnLoading } from "../dom.js";
import { appHooks, state } from "../state.js";

let _extractedGoodEnoughBar = "";
let _newDecisionAutofill = null;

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
    $("pairwise-progress").textContent = "All pairs compared — ready to apply calm, clean weights.";
    const p = document.createElement("p");
    p.textContent = `You completed ${total} quick head-to-head trade-offs. Click Apply Weights to update your 1–5 priorities automatically.`;
    body.append(p);
    return;
  }

  const pair = pw.pairs[pw.index];
  $("pairwise-progress").textContent = `Comparison ${pw.index + 1} of ${total} · Just pick the one that matters more right now`;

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

// ── Outcome Check-In Dialog ──────────────────────────────────────────────────

export function openOutcomeDialog(dec) {
  $("outcome-decision-id").value = dec.id;
  $("outcome-decision-subtitle").textContent = dec.title;
  $("outcome-takeaway").value = "";
  for (const b of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-outcome-rating]"))) {
    b.setAttribute("aria-pressed", String(b.dataset.outcomeRating === "glad"));
  }
  for (const b of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-worry-happened]"))) {
    b.setAttribute("aria-pressed", String(b.dataset.worryHappened === "no"));
  }
  openDialog($("outcome-dialog"), { initialFocus: "#outcome-cancel-btn" });
}

// ── New Decision Dialog (Shared 🤖 Autofill | Manual) ────────────────────────

export function syncModalPace(mode) {
  const target = ["guided", "quick", "deep"].includes(mode) ? mode : "guided";
  $("new-dec-mode-input").value = target;
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-modal-mode]"))) {
    btn.setAttribute("aria-pressed", String(btn.dataset.modalMode === target));
  }
}

export function syncModalRev(rev) {
  const target = ["two_way", "costly", "one_way"].includes(rev) ? rev : "two_way";
  $("new-dec-rev-input").value = target;
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-modal-rev]"))) {
    btn.setAttribute("aria-pressed", String(btn.dataset.modalRev === target));
  }
}

export function openNewDecisionDialog({ mode = "autofill" } = {}) {
  $("new-decision-modal-form").reset();
  _extractedGoodEnoughBar = "";
  syncModalPace(state.startMode || "guided");
  syncModalRev("two_way");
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
    mode: "autofill",
    onExtracted: (data) => {
      const f = data?.fields || data || {};
      const filled = [];
      if (f.title) {
        $("new-dec-title").value = f.title;
        filled.push($("new-dec-title"));
      }
      if (f.mode) syncModalPace(f.mode);
      if (f.reversibility) syncModalRev(f.reversibility);
      if (f.core_question) {
        $("new-dec-question").value = f.core_question;
        filled.push($("new-dec-question"));
      }
      if (f.deadline) {
        $("new-dec-deadline").value = f.deadline;
        filled.push($("new-dec-deadline"));
      }
      _extractedGoodEnoughBar = String(f.good_enough_bar || "").trim();
      if (f.brain_dump) {
        $("new-dec-dump").value = f.brain_dump;
        filled.push($("new-dec-dump"));
      }
      if (Array.isArray(f.options) && f.options.length > 0) {
        $("new-dec-options").value = f.options
          .map((o) => (typeof o === "string" ? o : o?.title || ""))
          .filter(Boolean)
          .join("\n");
        filled.push($("new-dec-options"));
      }
      if (Array.isArray(f.criteria) && f.criteria.length > 0) {
        $("new-dec-criteria").value = f.criteria
          .map((c) => (typeof c === "string" ? c : c?.name || ""))
          .filter(Boolean)
          .join("\n");
        filled.push($("new-dec-criteria"));
      }
      if (Array.isArray(f.parked) && f.parked.length > 0) {
        $("new-dec-parked").value = f.parked
          .map((p) => (typeof p === "string" ? p : p?.text || ""))
          .filter(Boolean)
          .join("\n");
        filled.push($("new-dec-parked"));
      }
      if (filled.length > 0) flashAutofilled(filled);
      return filled;
    },
  });

  $("new-decision-modal-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = $("new-dec-title").value.trim();
    const dump = $("new-dec-dump").value.trim();
    if (!title && !dump) {
      $("new-dec-title").focus();
      showToast("Add a decision title or context to continue.");
      return;
    }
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
      const data = await api("/api/decisions", {
        method: "POST",
        body: {
          title,
          mode: $("new-dec-mode-input").value || state.startMode || "guided",
          reversibility: $("new-dec-rev-input").value || "two_way",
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
      appHooks.setActiveTab("work");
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
