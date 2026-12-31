/* Decisions — Deep / Guided Options & Priorities (Criteria) Step Views */

import { ariaNotify, focusIfFinePointer, showToast, tbIcon } from "toolbox-ui";
import {
  api,
  clarifyCriterionForDecision,
  generateOptionsForDecision,
  generatePrioritiesForDecision,
  setCurrentBundle,
} from "../api.js";
import {
  composeFrameAnswer,
  makeChoiceChip,
  makeForm,
  makeGeneratingCard,
  makeInput,
  makeTextarea,
  makeUiIcon,
  setLabelWithIcon,
  setLabelWithRobotIcon,
  splitFrameAnswer,
} from "../dom.js";
import { openPairwiseDialog } from "../modals/dialogs.js";
import { appHooks, state } from "../state.js";

// ── Deep / Guided Step 2: Options + Inline Edit, Delete & Add ────────────────

export function renderDeepOptionsStep(container, dec, { guided = false } = {}) {
  const allOpts = dec.options || [];
  const isGenerating = state.generatingOptionsFor === dec.id;

  const card = document.createElement("div");
  card.className = "card";
  const head = document.createElement("div");
  head.className = "card-head";
  const headText = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = "Step 2 · What Are Your Options?";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent = guided
    ? "Keep, edit, or add the paths you are considering."
    : "List the options you are considering.";
  headText.append(h3, sub);

  const headActs = document.createElement("div");
  headActs.className = "action-row";
  const hasStatusQuo = allOpts.some((o) => /stay|nothing|current|wait/i.test(o.title));
  if (!hasStatusQuo && (!guided || allOpts.length > 0)) {
    const sqBtn = document.createElement("button");
    sqBtn.type = "button";
    sqBtn.className = "btn btn-ghost btn-sm";
    sqBtn.textContent = "+ Stay as-is";
    sqBtn.addEventListener("click", async () => {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options`, {
        method: "POST",
        body: { title: "Stay where I am for now" },
      });
      setCurrentBundle(data.decision, data.analysis);
      appHooks.renderWorkbench();
    });
    headActs.append(sqBtn);
  }
  if (!guided) {
    const genOptsBtn = document.createElement("button");
    genOptsBtn.type = "button";
    genOptsBtn.className = "btn btn-ai btn-sm";
    genOptsBtn.disabled = isGenerating;
    setLabelWithRobotIcon(
      genOptsBtn,
      isGenerating
        ? "Drafting..."
        : allOpts.length === 0
          ? "Suggest Options"
          : "Suggest More",
    );
    genOptsBtn.addEventListener("click", () => {
      generateOptionsForDecision(dec, { count: allOpts.length === 0 ? 4 : 3 });
    });
    headActs.append(genOptsBtn);
  }
  head.append(headText, headActs);
  card.append(head);

  if (isGenerating && allOpts.length === 0) {
    card.append(
      makeGeneratingCard(
        "Drafting starter options from your question & notes…",
        "",
      ),
    );
  }

  const renderOptBlock = (opt) => {
    const isEliminated = opt.status === "eliminated";
    const item = document.createElement("div");
    item.className = `option-item${isEliminated ? " eliminated" : ""}`;

    if (!isEliminated && state.editingOptionId === opt.id) {
      const editForm = makeForm("stack-sm");
      const titleEdit = makeTextarea("Option description", 2);
      titleEdit.value = opt.title || "";
      const sumEdit = makeTextarea("Optional brief note", 2);
      sumEdit.value = opt.summary || "";
      const editActs = document.createElement("div");
      editActs.className = "action-row";
      const saveBtn = document.createElement("button");
      saveBtn.type = "submit";
      saveBtn.className = "btn btn-primary btn-sm";
      saveBtn.textContent = "Save";
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-ghost btn-sm";
      cancelBtn.textContent = "Cancel";
      cancelBtn.addEventListener("click", () => {
        state.editingOptionId = "";
        appHooks.renderWorkbench();
      });
      editActs.append(saveBtn, cancelBtn);
      editForm.append(titleEdit, sumEdit, editActs);
      editForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const nextTitle = titleEdit.value.trim();
        if (!nextTitle) {
          titleEdit.focus();
          return;
        }
        saveBtn.disabled = true;
        try {
          const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}`, {
            method: "PATCH",
            body: { title: nextTitle, summary: sumEdit.value.trim() },
          });
          state.editingOptionId = "";
          setCurrentBundle(data.decision, data.analysis);
          appHooks.renderWorkbench();
        } catch (err) {
          saveBtn.disabled = false;
          showToast(err.message || "Could not update option.");
        }
      });
      item.append(editForm);
      return item;
    }

    const rHead = document.createElement("div");
    rHead.className = "item-head";
    const tWrap = document.createElement("div");
    const titleRow = document.createElement("div");
    titleRow.className = "inline-row";
    const t = document.createElement("div");
    t.className = "item-title";
    t.textContent = opt.title;
    titleRow.append(t);
    if (isEliminated) {
      const elimBadge = document.createElement("span");
      elimBadge.className = "badge";
      elimBadge.textContent = "Ruled out";
      titleRow.append(elimBadge);
    }
    tWrap.append(titleRow);
    if (opt.summary) {
      const s = document.createElement("p");
      s.className = "muted tiny";
      s.textContent = opt.summary;
      tWrap.append(s);
    }

    const right = document.createElement("div");
    right.className = "inline-row";

    if (isEliminated) {
      const restoreBtn = document.createElement("button");
      restoreBtn.type = "button";
      restoreBtn.className = "btn btn-secondary btn-sm";
      restoreBtn.setAttribute("aria-label", `Restore ${opt.title}`);
      const restoreSpan = document.createElement("span");
      restoreSpan.textContent = "Restore";
      restoreBtn.append(tbIcon("undo", "sm"), restoreSpan);
      restoreBtn.addEventListener("click", async () => {
        restoreBtn.disabled = true;
        try {
          const data = await api(
            `/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}/restore`,
            { method: "POST" },
          );
          setCurrentBundle(data.decision, data.analysis);
          appHooks.renderWorkbench();
          ariaNotify(`Restored ${opt.title}.`);
        } catch (err) {
          restoreBtn.disabled = false;
          showToast(err.message || "Could not restore option.");
        }
      });
      right.append(restoreBtn);
    } else {
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-sm";
      editBtn.setAttribute("aria-label", `Edit ${opt.title}`);
      const editSpan = document.createElement("span");
      editSpan.textContent = "Edit";
      editBtn.append(editSpan);
      editBtn.addEventListener("click", () => {
        state.editingOptionId = opt.id;
        state.addingNoteFor = null;
        appHooks.renderWorkbench();
      });

      const elimBtn = document.createElement("button");
      elimBtn.type = "button";
      elimBtn.className = "btn btn-ghost btn-sm";
      elimBtn.setAttribute("aria-label", `Rule out ${opt.title}`);
      const elimSpan = document.createElement("span");
      elimSpan.textContent = "Rule out";
      elimBtn.append(elimSpan);
      elimBtn.addEventListener("click", async () => {
        elimBtn.disabled = true;
        try {
          if (state.editingOptionId === opt.id) state.editingOptionId = "";
          if (state.addingNoteFor?.optionId === opt.id) state.addingNoteFor = null;
          const data = await api(
            `/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}/eliminate`,
            { method: "POST" },
          );
          setCurrentBundle(data.decision, data.analysis);
          appHooks.renderWorkbench();
          ariaNotify(`Ruled out ${opt.title}.`);
        } catch (err) {
          elimBtn.disabled = false;
          showToast(err.message || "Could not rule out option.");
        }
      });
      right.append(editBtn, elimBtn);
    }

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-danger";
    delBtn.setAttribute("aria-label", `Delete ${opt.title}`);
    delBtn.title = "Delete option";
    delBtn.append(makeUiIcon("close"));
    delBtn.addEventListener("click", async () => {
      try {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}`, {
          method: "DELETE",
        });
        setCurrentBundle(data.decision, data.analysis);
        appHooks.renderWorkbench();
      } catch (err) {
        showToast(err.message || "Could not delete option.");
      }
    });
    right.append(delBtn);
    rHead.append(tWrap, right);
    item.append(rHead);

    // Quick inline Upsides & Downsides/Worries (one thought at a time — no comma lists)
    const pros = Array.isArray(opt.pros) ? opt.pros : [];
    const cons = Array.isArray(opt.cons) ? opt.cons : [];
    const saveLists = async (nextPros, nextCons) => {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}`, {
        method: "PATCH",
        body: { pros: nextPros, cons: nextCons },
      });
      setCurrentBundle(data.decision, data.analysis);
      appHooks.renderWorkbench();
    };

    if (pros.length > 0 || cons.length > 0) {
      const notesList = document.createElement("div");
      notesList.className = "option-notes-list";
      const addChipRows = (items, kind) => {
        items.forEach((txt, idx) => {
          const row = document.createElement("div");
          row.className = `option-note-row option-note-${kind}`;
          const mark = document.createElement("span");
          mark.className = "option-note-mark";
          mark.setAttribute("aria-hidden", "true");
          mark.textContent = kind === "pros" ? "+" : "−";
          const body = document.createElement("span");
          body.className = "option-note-text";
          body.textContent = txt;
          const rm = document.createElement("button");
          rm.type = "button";
          rm.className = "btn-chip-close btn-icon-danger option-note-rm";
          rm.setAttribute("aria-label", `Remove ${kind === "pros" ? "upside" : "downside"}: ${txt}`);
          rm.append(makeUiIcon("close", "ui-icon-sm"));
          rm.addEventListener("click", async () => {
            rm.disabled = true;
            try {
              const nextPros = kind === "pros" ? pros.filter((_, i) => i !== idx) : pros;
              const nextCons = kind === "cons" ? cons.filter((_, i) => i !== idx) : cons;
              await saveLists(nextPros, nextCons);
            } catch (err) {
              rm.disabled = false;
              showToast(err.message || "Could not remove note.");
            }
          });
          row.append(mark, body, rm);
          notesList.append(row);
        });
      };
      addChipRows(pros, "pros");
      addChipRows(cons, "cons");
      item.append(notesList);
    }

    if (isEliminated) {
      return item;
    }

    const activeKind = state.addingNoteFor?.optionId === opt.id ? state.addingNoteFor.kind : "";
    const actionsRow = document.createElement("div");
    actionsRow.className = "option-note-actions";
    for (const [kind, label, tip] of [
      ["pros", "+ Upside", "Jot down something that pulls you toward this option"],
      ["cons", "+ Downside / worry", "Jot down a worry, risk, or drawback about this option"],
    ]) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "tb-chip";
      b.textContent = label;
      b.title = tip;
      b.setAttribute("aria-pressed", String(activeKind === kind));
      b.addEventListener("click", () => {
        state.addingNoteFor = activeKind === kind ? null : { optionId: opt.id, kind };
        appHooks.renderWorkbench();
      });
      actionsRow.append(b);
    }
    item.append(actionsRow);

    if (activeKind) {
      const noteForm = makeForm("option-note-form");
      const noteIn = makeInput(
        "text",
        activeKind === "pros" ? "What pulls you toward this?" : "Risk, concern, or downside",
      );
      noteIn.setAttribute(
        "aria-label",
        `${activeKind === "pros" ? "Upside" : "Downside or worry"} for ${opt.title}`,
      );
      noteIn.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          state.addingNoteFor = null;
          appHooks.renderWorkbench();
        }
      });
      const addBtn = document.createElement("button");
      addBtn.type = "submit";
      addBtn.className = "btn btn-secondary btn-sm";
      addBtn.textContent = "Add";
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-ghost btn-sm";
      cancelBtn.textContent = "Cancel";
      cancelBtn.addEventListener("click", () => {
        state.addingNoteFor = null;
        appHooks.renderWorkbench();
      });
      noteForm.append(noteIn, addBtn, cancelBtn);
      noteForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const val = noteIn.value.trim();
        if (!val) {
          noteIn.focus();
          return;
        }
        addBtn.disabled = true;
        try {
          const nextPros = activeKind === "pros" ? [...pros, val] : pros;
          const nextCons = activeKind === "cons" ? [...cons, val] : cons;
          state.addingNoteFor = null;
          await saveLists(nextPros, nextCons);
        } catch (err) {
          addBtn.disabled = false;
          showToast(err.message || "Could not save note.");
        }
      });
      noteForm.classList.add("tb-panel-swap");
      noteForm.setAttribute("data-tb-reveal", "");
      item.append(noteForm);
      window.requestAnimationFrame(() => focusIfFinePointer(noteIn, { force: true, preventScroll: true }));
    }
    return item;
  };

  // Active contenders first, then soft-eliminated options clearly documented below
  const activeOpts = allOpts.filter((o) => o.status !== "eliminated");
  const eliminatedOpts = allOpts.filter((o) => o.status === "eliminated");
  if (activeOpts.length > 0) {
    const stack = document.createElement("div");
    stack.className = "stack-sm";
    for (const o of activeOpts) stack.append(renderOptBlock(o));
    card.append(stack);
  }
  if (eliminatedOpts.length > 0) {
    const elimGroup = document.createElement("div");
    elimGroup.className = "eliminated-options-group stack-sm";
    const elimLabel = document.createElement("span");
    elimLabel.className = "eyebrow";
    elimLabel.textContent = `Ruled Out (${eliminatedOpts.length})`;
    elimGroup.append(elimLabel);
    for (const o of eliminatedOpts) elimGroup.append(renderOptBlock(o));
    card.append(elimGroup);
  }

  // Add your own option
  const addForm = makeForm("textarea-add-form");
  const titleIn = makeTextarea(allOpts.length === 0 ? "Add an option..." : "Add another option...", 2);
  const addFoot = document.createElement("div");
  addFoot.className = "textarea-add-foot";
  const addHint = document.createElement("span");
  addHint.className = "muted tiny";
  addHint.textContent = "Cmd/Ctrl + Enter to add";
  const addBtn = document.createElement("button");
  addBtn.type = "submit";
  addBtn.className = "btn btn-secondary btn-sm";
  addBtn.textContent = "+ Add Option";
  addFoot.append(addHint, addBtn);
  addForm.append(titleIn, addFoot);

  titleIn.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      addForm.requestSubmit();
    }
  });

  addForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = titleIn.value.trim();
    if (!title) {
      titleIn.focus();
      return;
    }
    addBtn.disabled = true;
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options`, {
        method: "POST",
        body: { title },
      });
      setCurrentBundle(data.decision, data.analysis);
      appHooks.renderWorkbench();
    } catch (err) {
      addBtn.disabled = false;
      showToast(err.message || "Could not add option.");
    }
  });
  card.append(addForm);

  container.append(card);
}

// ── Deep / Guided Step 3: Priorities + Inline Clarify, Edit & Add ────────────

export function renderCriterionClarifyPanel(dec, crit) {
  const entry = state.criterionClarify.get(crit.id);
  if (!entry) return null;

  const box = document.createElement("div");
  box.className = "crit-clarify";

  const head = document.createElement("div");
  head.className = "guide-head";
  const lbl = document.createElement("span");
  lbl.className = "eyebrow";
  lbl.textContent = "Quick check-in";
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn btn-ghost btn-sm";
  closeBtn.textContent = Object.values(entry.answers || {}).some(Boolean) ? "Done" : "Skip";
  closeBtn.addEventListener("click", () => {
    state.criterionClarify.delete(crit.id);
    appHooks.renderWorkbench();
  });
  head.append(lbl, closeBtn);
  box.append(head);

  if (entry.loading && !entry.data) {
    const p = document.createElement("p");
    p.className = "guide-loading muted tiny";
    p.setAttribute("aria-busy", "true");
    const sp = document.createElement("progress");
    sp.className = "tb-spinner tb-spinner-sm";
    sp.setAttribute("aria-label", "Loading");
    const msg = document.createElement("span");
    msg.textContent = "Preparing clarifying questions…";
    p.append(sp, msg);
    box.append(p);
    return box;
  }
  if (entry.error && !entry.data) {
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = entry.error;
    box.append(p);
    return box;
  }
  const data = entry.data || {};
  if (data.observation) {
    const obs = document.createElement("p");
    obs.className = "muted tiny";
    obs.style.margin = "0";
    obs.textContent = data.observation;
    box.append(obs);
  }

  const persistAnswers = async ({ rerender = true } = {}) => {
    const parts = [];
    for (const q of data.questions || []) {
      const a = String(entry.answers[q.question] || "").trim();
      if (a) parts.push(a);
    }
    const desc = parts.join(" · ").slice(0, 300);
    try {
      const resp = await api(
        `/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(crit.id)}`,
        {
          method: "PATCH",
          body: { description: desc, clear_scores: true },
        },
      );
      if (state.currentDecision?.id === dec.id) {
        const keepStep = state.currentDecision.current_step;
        setCurrentBundle({ ...resp.decision, current_step: keepStep }, resp.analysis);
        if (rerender) appHooks.renderWorkbench();
      }
    } catch (err) {
      showToast(err.message || "Could not save clarification.");
    }
  };

  for (const q of data.questions || []) {
    const wrap = document.createElement("div");
    wrap.className = "guide-q";
    const ql = document.createElement("p");
    ql.className = "guide-q-text tiny";
    ql.textContent = q.question;
    const chips = document.createElement("div");
    chips.className = "choice-chips";
    const parsed = splitFrameAnswer(entry.answers[q.question] || "", q.choices || []);
    const other = makeInput(
      "text",
      parsed.choice ? "Add context (optional)…" : "Add note or answer in your words…",
    );
    other.className = `choice-other${parsed.note ? " has-value" : ""}`;
    other.setAttribute("aria-label", `${q.question} — add context or answer in your words`);
    other.value = parsed.note;

    for (const choice of q.choices || []) {
      chips.append(
        makeChoiceChip(choice, parsed.choice === choice, () => {
          const nextChoice = parsed.choice === choice ? "" : choice;
          entry.answers[q.question] = composeFrameAnswer(nextChoice, other.value.trim());
          persistAnswers({ rerender: true });
        }),
      );
    }

    let noteTimer = null;
    const saveNote = (immediate = false) => {
      const noteVal = other.value.trim();
      other.classList.toggle("has-value", Boolean(noteVal));
      const latestParsed = splitFrameAnswer(entry.answers[q.question] || "", q.choices || []);
      entry.answers[q.question] = composeFrameAnswer(latestParsed.choice, noteVal);
      closeBtn.textContent = Object.values(entry.answers).some(Boolean) ? "Done" : "Skip";
      if (noteTimer) clearTimeout(noteTimer);
      if (immediate) {
        persistAnswers({ rerender: false });
      } else {
        noteTimer = window.setTimeout(() => persistAnswers({ rerender: false }), 450);
      }
    };
    other.addEventListener("input", () => saveNote(false));
    other.addEventListener("change", () => saveNote(true));
    chips.append(other);
    wrap.append(ql, chips);
    box.append(wrap);
  }
  return box;
}

export function renderDeepCriteriaStep(container, dec, { guided = false } = {}) {
  const criteria = dec.criteria || [];
  const isGenerating = state.generatingPrioritiesFor === dec.id;

  const card = document.createElement("div");
  card.className = "card";

  const head = document.createElement("div");
  head.className = "card-head";
  const text = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = "Step 3 · What Matters Most?";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent = guided
    ? "Define the criteria that separate your options."
    : dec.pairwise_completed_at
      ? "Priorities ranked. Edit or re-rank anytime."
      : "List key criteria, then rank them pairwise.";
  text.append(h3, sub);

  const headActs = document.createElement("div");
  headActs.className = "action-row";
  if (!guided) {
    const genBtn = document.createElement("button");
    genBtn.type = "button";
    genBtn.className = "btn btn-ai btn-sm";
    genBtn.disabled = isGenerating;
    setLabelWithRobotIcon(
      genBtn,
      isGenerating
        ? "Drafting..."
        : criteria.length === 0
          ? "Suggest Priorities"
          : "Suggest More",
    );
    genBtn.addEventListener("click", () => {
      generatePrioritiesForDecision(dec, { count: criteria.length === 0 ? 5 : 3 });
    });
    const pairBtn = document.createElement("button");
    pairBtn.type = "button";
    pairBtn.className = `btn btn-sm ${dec.pairwise_completed_at ? "btn-secondary" : "btn-primary"}`;
    if (dec.pairwise_completed_at) {
      pairBtn.textContent = "Re-rank (Pairwise)";
    } else {
      setLabelWithIcon(pairBtn, "Rank Two at a Time", "arrow-right");
    }
    pairBtn.disabled = criteria.length < 2 || isGenerating;
    pairBtn.addEventListener("click", () => openPairwiseDialog(dec));
    headActs.append(genBtn, pairBtn);
  }
  head.append(text, headActs);
  card.append(head);

  if (isGenerating && criteria.length === 0) {
    card.append(
      makeGeneratingCard(
        "Drafting tailored priorities from your options & notes…",
        "",
      ),
    );
  }

  // Generated / existing priorities list FIRST (editable inline!)
  if (criteria.length > 0) {
    const list = document.createElement("div");
    list.className = "stack-sm";
    for (const c of criteria) {
      const item = document.createElement("div");
      item.className = "criterion-item";

      if (state.editingCriterionId === c.id) {
        const editForm = makeForm("stack-sm");
        const nameEdit = makeInput("text", "Priority name");
        nameEdit.value = c.name || "";
        const descEdit = makeTextarea("Short description (optional)", 2);
        descEdit.value = c.description || "";
        const editActs = document.createElement("div");
        editActs.className = "action-row";
        const saveBtn = document.createElement("button");
        saveBtn.type = "submit";
        saveBtn.className = "btn btn-primary btn-sm";
        saveBtn.textContent = "Save";
        const cancelBtn = document.createElement("button");
        cancelBtn.type = "button";
        cancelBtn.className = "btn btn-ghost btn-sm";
        cancelBtn.textContent = "Cancel";
        cancelBtn.addEventListener("click", () => {
          state.editingCriterionId = "";
          appHooks.renderWorkbench();
        });
        editActs.append(saveBtn, cancelBtn);
        editForm.append(nameEdit, descEdit, editActs);
        editForm.addEventListener("submit", async (e) => {
          e.preventDefault();
          const newName = nameEdit.value.trim();
          if (!newName) {
            nameEdit.focus();
            return;
          }
          saveBtn.disabled = true;
          try {
            const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(c.id)}`, {
              method: "PATCH",
              body: { name: newName, description: descEdit.value.trim() },
            });
            state.editingCriterionId = "";
            setCurrentBundle(data.decision, data.analysis);
            appHooks.renderWorkbench();
          } catch (err) {
            saveBtn.disabled = false;
            showToast(err.message || "Could not update priority.");
          }
        });
        item.append(editForm);
        list.append(item);
        continue;
      }

      const rHead = document.createElement("div");
      rHead.className = "item-head";

      const left = document.createElement("div");
      const titleRow = document.createElement("div");
      titleRow.className = "inline-row";
      const t = document.createElement("span");
      t.className = "item-title";
      t.textContent = c.name;
      titleRow.append(t);
      if (c.is_dealbreaker) {
        const db = document.createElement("span");
        db.className = "badge badge-danger";
        db.textContent = "Must-Have";
        titleRow.append(db);
      }
      left.append(titleRow);
      if (c.description) {
        const p = document.createElement("p");
        p.className = "muted tiny";
        p.textContent = c.description;
        left.append(p);
      }

      const right = document.createElement("div");
      right.className = "inline-row";
      if (dec.pairwise_completed_at && !guided) {
        const wBadge = document.createElement("span");
        wBadge.className = `badge ${Number(c.weight) >= 4 ? "badge-accent" : ""} num`;
        wBadge.textContent = `Weight ${c.weight}/5`;
        right.append(wBadge);
      }

      if (guided && !c.description && !state.criterionClarify.has(c.id)) {
        const clarBtn = document.createElement("button");
        clarBtn.type = "button";
        clarBtn.className = "btn btn-ghost btn-sm";
        clarBtn.textContent = "Clarify";
        clarBtn.title = "Have the guide ask 1–2 quick questions to pin down what this means";
        clarBtn.addEventListener("click", () => clarifyCriterionForDecision(dec, c.id));
        right.append(clarBtn);
      }

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => {
        state.editingCriterionId = c.id;
        appHooks.renderWorkbench();
      });

      const dbBtn = document.createElement("button");
      dbBtn.type = "button";
      dbBtn.className = `btn btn-sm ${c.is_dealbreaker ? "btn-danger" : "btn-ghost"}`;
      dbBtn.setAttribute("aria-pressed", String(Boolean(c.is_dealbreaker)));
      if (c.is_dealbreaker) {
        const lbl = document.createElement("span");
        lbl.textContent = "Must-Have";
        dbBtn.append(tbIcon("check", "sm"), lbl);
      } else {
        const lbl = document.createElement("span");
        lbl.textContent = "Must-Have";
        dbBtn.append(lbl);
      }
      dbBtn.addEventListener("click", async () => {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(c.id)}`, {
          method: "PATCH",
          body: { is_dealbreaker: !c.is_dealbreaker },
        });
        setCurrentBundle(data.decision, data.analysis);
        appHooks.renderWorkbench();
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-danger";
      delBtn.setAttribute("aria-label", `Remove ${c.name}`);
      delBtn.append(makeUiIcon("close"));
      delBtn.addEventListener("click", async () => {
        state.criterionClarify.delete(c.id);
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(c.id)}`, {
          method: "DELETE",
        });
        setCurrentBundle(data.decision, data.analysis);
        appHooks.renderWorkbench();
      });

      right.append(editBtn, dbBtn, delBtn);
      rHead.append(left, right);
      item.append(rHead);
      if (guided) {
        const clarPanel = renderCriterionClarifyPanel(dec, c);
        if (clarPanel) item.append(clarPanel);
      }
      list.append(item);
    }
    card.append(list);
  }

  // Add your own priority
  const addForm = makeForm("textarea-add-form");
  const nameIn = makeTextarea(criteria.length === 0 ? "Add a priority..." : "Add another priority...", 2);
  const addFoot = document.createElement("div");
  addFoot.className = "textarea-add-foot";
  const addHint = document.createElement("span");
  addHint.className = "muted tiny";
  addHint.textContent = "Cmd/Ctrl + Enter to add";
  const addBtn = document.createElement("button");
  addBtn.type = "submit";
  addBtn.className = "btn btn-secondary btn-sm";
  addBtn.textContent = "+ Add Priority";
  addFoot.append(addHint, addBtn);
  addForm.append(nameIn, addFoot);

  nameIn.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      addForm.requestSubmit();
    }
  });

  addForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = nameIn.value.trim();
    if (!name) {
      nameIn.focus();
      return;
    }
    addBtn.disabled = true;
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria`, {
        method: "POST",
        body: { name, weight: guided ? 4 : 3, is_dealbreaker: false },
      });
      setCurrentBundle(data.decision, data.analysis);
      appHooks.renderWorkbench();
      if (guided && data.criterion?.id) {
        clarifyCriterionForDecision(data.decision, data.criterion.id);
      }
    } catch (err) {
      addBtn.disabled = false;
      showToast(err.message || "Could not add priority.");
    }
  });
  card.append(addForm);

  // Required Pairwise Priority Check banner when priorities haven't been ranked yet
  if (!guided && criteria.length >= 2 && !dec.pairwise_completed_at) {
    const nudge = document.createElement("div");
    nudge.className = "calm-nudge";
    const msg = document.createElement("span");
    msg.className = "tiny";
    msg.textContent = "Compare priorities in pairs to set weights for Step 4.";
    const goBtn = document.createElement("button");
    goBtn.type = "button";
    goBtn.className = "btn btn-primary btn-sm";
    setLabelWithIcon(goBtn, "Start Pairwise Check", "arrow-right");
    goBtn.addEventListener("click", () => openPairwiseDialog(dec, { advanceToStep: 4 }));
    nudge.append(msg, goBtn);
    card.append(nudge);
  }

  container.append(card);
}
