/* Decisions — Deep / Guided Options & Priorities (Criteria) Step Views */

import { ariaNotify, createCardActions, focusIfFinePointer, showToast } from "toolbox-ui";
import {
  api,
  clarifyCriterionForDecision,
  generatePrioritiesForDecision,
  refineAndAddOption,
  refineAndAddPriority,
  refineExistingOption,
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
  setLabelWithRobotIcon,
  splitFrameAnswer,
} from "../dom.js";
import { openCriterionEditDialog, openOptionEditDialog, openPairwiseDialog } from "../modals/dialogs.js";
import { appHooks, state } from "../state.js";

// ── Deep / Guided Step 2: Options + Upside/Downside Drawers, Modal Edit & Add ─

export function renderDeepOptionsStep(container, dec, { guided = false } = {}) {
  const allOpts = dec.options || [];

  const card = document.createElement("div");
  card.className = "card step-list-card";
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
  head.append(headText);
  card.append(head);

  const renderOptBlock = (opt) => {
    const isEliminated = opt.status === "eliminated";
    const activeKind = !isEliminated && state.addingNoteFor?.optionId === opt.id ? state.addingNoteFor.kind : "";
    const item = document.createElement("div");
    item.className = `option-item${isEliminated ? " eliminated" : ""}`;

    const content = document.createElement("div");
    content.className = "item-content";

    const body = document.createElement("div");
    body.className = "item-body";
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
    body.append(titleRow);
    if (opt.summary) {
      const s = document.createElement("p");
      s.className = "muted tiny";
      s.textContent = opt.summary;
      body.append(s);
    }
    content.append(body);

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
          const noteBody = document.createElement("span");
          noteBody.className = "option-note-text";
          noteBody.textContent = txt;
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
              showToast(err.message || "Could not remove note.", { tone: "danger" });
            }
          });
          row.append(mark, noteBody, rm);
          notesList.append(row);
        });
      };
      addChipRows(pros, "pros");
      addChipRows(cons, "cons");
      content.append(notesList);
    }

    item.append(content);

    const deleteOption = async (btn = null) => {
      if (btn) btn.disabled = true;
      try {
        if (state.addingNoteFor?.optionId === opt.id) state.addingNoteFor = null;
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}`, {
          method: "DELETE",
        });
        setCurrentBundle(data.decision, data.analysis);
        appHooks.renderWorkbench();
      } catch (err) {
        if (btn) btn.disabled = false;
        showToast(err.message || "Could not delete option.", { tone: "danger" });
      }
    };

    /** @type {import("toolbox-ui").CardPrimaryAction[]} */
    const primaryActions = [];
    /** @type {import("toolbox-ui").ActionMenuItem[]} */
    const overflowActions = [];

    if (isEliminated) {
      primaryActions.push(
        {
          label: "Restore",
          icon: "undo",
          variant: "primary",
          ariaLabel: `Restore ${opt.title}`,
          onClick: async (_ev, restoreBtn) => {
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
              showToast(err.message || "Could not restore option.", { tone: "danger" });
            }
          },
        },
        {
          label: "Delete",
          icon: "trash",
          variant: "danger",
          ariaLabel: `Delete ${opt.title}`,
          onClick: (_ev, delBtn) => deleteOption(delBtn),
        },
      );
    } else {
      primaryActions.push(
        {
          label: "Upside",
          icon: "plus",
          active: activeKind === "pros",
          pressed: activeKind === "pros",
          title: "Note something that pulls you toward this option",
          ariaLabel: `Add upside for ${opt.title}`,
          onClick: () => {
            state.addingNoteFor = activeKind === "pros" ? null : { optionId: opt.id, kind: "pros" };
            appHooks.renderWorkbench();
          },
        },
        {
          label: "Downside",
          icon: "plus",
          active: activeKind === "cons",
          pressed: activeKind === "cons",
          title: "Note a risk, worry, or drawback about this option",
          ariaLabel: `Add downside for ${opt.title}`,
          onClick: () => {
            state.addingNoteFor = activeKind === "cons" ? null : { optionId: opt.id, kind: "cons" };
            appHooks.renderWorkbench();
          },
        },
      );

      overflowActions.push({
        label: "Edit",
        icon: "edit",
        onSelect: () => {
          state.addingNoteFor = null;
          openOptionEditDialog(dec, opt);
        },
      });

      if (!opt.summary) {
        const isRefiningThis = state.refiningOptionId === opt.id;
        overflowActions.push({
          label: isRefiningThis ? "Refining..." : "Refine",
          icon: "robot",
          tone: "accent",
          disabled: isRefiningThis,
          onSelect: () => refineExistingOption(dec, opt.id),
        });
      }

      overflowActions.push(
        {
          label: "Rule out",
          icon: "ban",
          onSelect: async () => {
            try {
              if (state.addingNoteFor?.optionId === opt.id) state.addingNoteFor = null;
              const data = await api(
                `/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}/eliminate`,
                { method: "POST" },
              );
              setCurrentBundle(data.decision, data.analysis);
              appHooks.renderWorkbench();
              ariaNotify(`Ruled out ${opt.title}.`);
            } catch (err) {
              showToast(err.message || "Could not rule out option.", { tone: "danger" });
            }
          },
        },
        { divider: true },
        {
          label: "Delete",
          icon: "trash",
          tone: "danger",
          onSelect: () => deleteOption(),
        },
      );
    }

    item.append(
      createCardActions({
        ariaLabel: `Actions for ${opt.title}`,
        moreLabel: `More actions for ${opt.title}`,
        primary: primaryActions,
        overflow: overflowActions,
      }),
    );

    if (!isEliminated && activeKind) {
      const drawer = document.createElement("div");
      drawer.className = "tb-card-drawer";
      drawer.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          e.stopPropagation();
          state.addingNoteFor = null;
          appHooks.renderWorkbench();
        }
      });
      const noteForm = makeForm("option-note-form");
      const noteIn = makeInput(
        "text",
        activeKind === "pros" ? "Add an upside..." : "Add a downside or worry...",
      );
      noteIn.setAttribute(
        "aria-label",
        `${activeKind === "pros" ? "Upside" : "Downside or worry"} for ${opt.title}`,
      );
      const addBtn = document.createElement("button");
      addBtn.type = "submit";
      addBtn.className = "btn btn-primary btn-sm";
      const addSpan = document.createElement("span");
      addSpan.textContent = "Add";
      addBtn.append(addSpan);
      noteForm.append(noteIn, addBtn);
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
          showToast(err.message || "Could not save note.", { tone: "danger" });
        }
      });
      drawer.append(noteForm);
      item.append(drawer);
      window.requestAnimationFrame(() => focusIfFinePointer(noteIn, { preventScroll: true }));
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

  // Standalone Option Composer Card (plain manual add OR AI-refined add)
  const addForm = makeForm("card composer-card");
  const inputId = `option-add-${dec.id}`;
  const titleLbl = document.createElement("label");
  titleLbl.htmlFor = inputId;
  titleLbl.className = "visually-hidden";
  titleLbl.textContent = allOpts.length === 0 ? "Add an option" : "Add another option";
  const titleIn = makeTextarea(
    allOpts.length === 0 ? "Add an option..." : "Add another option...",
    2,
    "composer-textarea tb-autogrow",
  );
  titleIn.id = inputId;

  const isRefiningNew = state.refiningOptionFor === dec.id;
  /** @type {HTMLDivElement | null} */
  let composerBar = null;
  const setComposerBusy = (busy, refining = false) => {
    if (!composerBar) return;
    const btns = /** @type {NodeListOf<HTMLButtonElement>} */ (composerBar.querySelectorAll(".tb-card-act"));
    btns.forEach((b) => {
      b.disabled = busy;
      if (busy) b.setAttribute("aria-disabled", "true");
      else b.removeAttribute("aria-disabled");
    });
    const refineSpan = btns[0]?.querySelector("span");
    if (refineSpan) refineSpan.textContent = refining ? "Refining..." : "Refine & Add";
  };

  /** @type {import("toolbox-ui").CardPrimaryAction[]} */
  const composerActions = [
    {
      label: isRefiningNew ? "Refining..." : "Refine & Add",
      icon: "robot",
      variant: "ai",
      disabled: isRefiningNew,
      title: "Shape your rough idea into a clear option and summary with AI",
      onClick: async () => {
        const raw = titleIn.value.trim();
        if (!raw) {
          titleIn.focus();
          return;
        }
        setComposerBusy(true, true);
        const ok = await refineAndAddOption(dec, raw);
        if (!ok) {
          setComposerBusy(false, false);
        }
      },
    },
    {
      label: "Add Option",
      icon: "plus",
      variant: "primary",
      disabled: isRefiningNew,
      onClick: () => addForm.requestSubmit(),
    },
  ];
  composerBar = createCardActions({
    ariaLabel: "Add option actions",
    primary: composerActions,
  });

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
    setComposerBusy(true, false);
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options`, {
        method: "POST",
        body: { title },
      });
      setCurrentBundle(data.decision, data.analysis);
      appHooks.renderWorkbench();
    } catch (err) {
      setComposerBusy(false, false);
      showToast(err.message || "Could not add option.", { tone: "danger" });
    }
  });

  addForm.append(titleLbl, titleIn, composerBar);
  card.append(addForm);

  container.append(card);
}

// ── Deep / Guided Step 3: Priorities + Clarify Drawer, Modal Edit & Add ─────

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
      showToast(err.message || "Could not save clarification.", { tone: "danger" });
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
  card.className = "card step-list-card";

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
      : "List key criteria. Optionally rank them pairwise.";
  text.append(h3, sub);

  if (!guided) {
    const headActs = document.createElement("div");
    headActs.className = "action-row";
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
    pairBtn.className = "btn btn-sm btn-secondary";
    pairBtn.textContent = dec.pairwise_completed_at ? "Re-rank (Pairwise)" : "Rank Pairwise";
    pairBtn.disabled = criteria.length < 2 || isGenerating;
    pairBtn.addEventListener("click", () => openPairwiseDialog(dec));
    headActs.append(genBtn, pairBtn);
    head.append(text, headActs);
  } else {
    head.append(text);
  }
  card.append(head);

  if (isGenerating && criteria.length === 0) {
    card.append(
      makeGeneratingCard(
        "Drafting tailored priorities from your options & notes…",
        "",
      ),
    );
  }

  if (criteria.length > 0) {
    const list = document.createElement("div");
    list.className = "stack-sm";
    for (const c of criteria) {
      const isClarifying = guided && state.criterionClarify.has(c.id);
      const showClarify = guided && (!c.description || isClarifying);
      const item = document.createElement("div");
      item.className = "criterion-item";

      const content = document.createElement("div");
      content.className = "item-content";

      const body = document.createElement("div");
      body.className = "item-body";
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
      if (dec.pairwise_completed_at && !guided) {
        const wBadge = document.createElement("span");
        wBadge.className = `badge ${Number(c.weight) >= 4 ? "badge-accent" : ""} num`;
        wBadge.textContent = `Weight ${c.weight}/5`;
        titleRow.append(wBadge);
      }
      body.append(titleRow);
      if (c.description) {
        const p = document.createElement("p");
        p.className = "muted tiny";
        p.textContent = c.description;
        body.append(p);
      }
      content.append(body);
      item.append(content);

      const deleteCriterion = async (btn = null) => {
        if (btn) btn.disabled = true;
        try {
          state.criterionClarify.delete(c.id);
          const data = await api(
            `/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(c.id)}`,
            { method: "DELETE" },
          );
          setCurrentBundle(data.decision, data.analysis);
          appHooks.renderWorkbench();
        } catch (err) {
          if (btn) btn.disabled = false;
          showToast(err.message || "Could not delete priority.", { tone: "danger" });
        }
      };

      /** @type {import("toolbox-ui").CardPrimaryAction} */
      const mustHaveAction = {
        label: "Must-Have",
        icon: c.is_dealbreaker ? "check" : undefined,
        active: Boolean(c.is_dealbreaker),
        pressed: Boolean(c.is_dealbreaker),
        onClick: async (_ev, btn) => {
          btn.disabled = true;
          try {
            const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(c.id)}`, {
              method: "PATCH",
              body: { is_dealbreaker: !c.is_dealbreaker },
            });
            setCurrentBundle(data.decision, data.analysis);
            appHooks.renderWorkbench();
          } catch (err) {
            btn.disabled = false;
            showToast(err.message || "Could not update priority.", { tone: "danger" });
          }
        },
      };

      /** @type {import("toolbox-ui").CardPrimaryAction[]} */
      const primaryActions = [];
      /** @type {import("toolbox-ui").ActionMenuItem[]} */
      const overflowActions = [];

      if (showClarify) {
        primaryActions.push(
          {
            label: "Clarify",
            icon: "robot",
            variant: "ai",
            active: isClarifying,
            pressed: isClarifying,
            title: "Ask AI for 1–2 quick questions to pin down what this means",
            onClick: () => {
              if (isClarifying) {
                state.criterionClarify.delete(c.id);
                appHooks.renderWorkbench();
              } else {
                clarifyCriterionForDecision(dec, c.id);
              }
            },
          },
          mustHaveAction,
        );
        overflowActions.push(
          {
            label: "Edit",
            icon: "edit",
            onSelect: () => openCriterionEditDialog(dec, c),
          },
          { divider: true },
          {
            label: "Delete",
            icon: "trash",
            tone: "danger",
            onSelect: () => deleteCriterion(),
          },
        );
      } else {
        primaryActions.push(
          mustHaveAction,
          {
            label: "Edit",
            icon: "edit",
            ariaLabel: `Edit ${c.name}`,
            onClick: () => openCriterionEditDialog(dec, c),
          },
          {
            label: "Delete",
            icon: "trash",
            variant: "danger",
            ariaLabel: `Delete ${c.name}`,
            onClick: (_ev, btn) => deleteCriterion(btn),
          },
        );
      }

      item.append(
        createCardActions({
          ariaLabel: `Actions for ${c.name}`,
          moreLabel: `More actions for ${c.name}`,
          primary: primaryActions,
          overflow: overflowActions,
        }),
      );

      if (isClarifying) {
        const clarPanel = renderCriterionClarifyPanel(dec, c);
        if (clarPanel) {
          const drawer = document.createElement("div");
          drawer.className = "tb-card-drawer";
          drawer.addEventListener("keydown", (e) => {
            if (e.key === "Escape") {
              e.preventDefault();
              e.stopPropagation();
              state.criterionClarify.delete(c.id);
              appHooks.renderWorkbench();
            }
          });
          drawer.append(clarPanel);
          item.append(drawer);
        }
      }

      list.append(item);
    }
    card.append(list);
  }

  // Standalone Priority Composer Card (plain manual add OR AI-refined add)
  const addForm = makeForm("card composer-card");
  const critInputId = `criterion-add-${dec.id}`;
  const nameLbl = document.createElement("label");
  nameLbl.htmlFor = critInputId;
  nameLbl.className = "visually-hidden";
  nameLbl.textContent = criteria.length === 0 ? "Add a priority" : "Add another priority";
  const nameIn = makeTextarea(
    criteria.length === 0 ? "Add a priority..." : "Add another priority...",
    2,
    "composer-textarea tb-autogrow",
  );
  nameIn.id = critInputId;

  const isRefiningNewCrit = state.refiningPriorityFor === dec.id;
  /** @type {HTMLDivElement | null} */
  let critComposerBar = null;
  const setCritComposerBusy = (busy, refining = false) => {
    if (!critComposerBar) return;
    const btns = /** @type {NodeListOf<HTMLButtonElement>} */ (critComposerBar.querySelectorAll(".tb-card-act"));
    btns.forEach((b) => {
      b.disabled = busy;
      if (busy) b.setAttribute("aria-disabled", "true");
      else b.removeAttribute("aria-disabled");
    });
    const refineSpan = btns[0]?.querySelector("span");
    if (refineSpan) refineSpan.textContent = refining ? "Refining..." : "Refine & Add";
  };

  /** @type {import("toolbox-ui").CardPrimaryAction[]} */
  const critComposerActions = [
    {
      label: isRefiningNewCrit ? "Refining..." : "Refine & Add",
      icon: "robot",
      variant: "ai",
      disabled: isRefiningNewCrit,
      title: "Shape your rough concern into a clear priority and description with AI",
      onClick: async () => {
        const raw = nameIn.value.trim();
        if (!raw) {
          nameIn.focus();
          return;
        }
        setCritComposerBusy(true, true);
        const ok = await refineAndAddPriority(dec, raw);
        if (!ok) {
          setCritComposerBusy(false, false);
        }
      },
    },
    {
      label: "Add Priority",
      icon: "plus",
      variant: "primary",
      disabled: isRefiningNewCrit,
      onClick: () => addForm.requestSubmit(),
    },
  ];
  critComposerBar = createCardActions({
    ariaLabel: "Add priority actions",
    primary: critComposerActions,
  });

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
    setCritComposerBusy(true, false);
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria`, {
        method: "POST",
        body: { name, weight: guided ? 4 : 3, is_dealbreaker: false },
      });
      setCurrentBundle(data.decision, data.analysis);
      appHooks.renderWorkbench();
    } catch (err) {
      setCritComposerBusy(false, false);
      showToast(err.message || "Could not add priority.", { tone: "danger" });
    }
  });

  addForm.append(nameLbl, nameIn, critComposerBar);
  card.append(addForm);

  container.append(card);
}
