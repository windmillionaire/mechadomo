/* Decisions — Quick Mode Step 2: Compare & Gut-Check View */

import { ariaNotify, showToast, tbIcon } from "toolbox-ui";
import {
  api,
  generateOptionsForDecision,
  generatePrioritiesForDecision,
  refineAndAddOption,
  refineExistingOption,
  setCurrentBundle,
} from "../api.js";
import {
  makeForm,
  makeGeneratingCard,
  makeTextarea,
  makeUiIcon,
  setLabelWithRobotIcon,
} from "../dom.js";
import { appHooks, state } from "../state.js";
import { renderGutCheckCard, renderOneCriterionScorer, renderStandingsCard } from "./scoring.js";

export function renderQuickCompareStep(container, dec, analysis) {
  const allOpts = dec.options || [];
  const allCrits = dec.criteria || [];
  const isGenOpts = state.generatingOptionsFor === dec.id;
  const isGenCrits = state.generatingPrioritiesFor === dec.id;

  // Compact Options Card (Manual-first, adviser on-demand)
  const optCard = document.createElement("div");
  optCard.className = "card";
  const optHead = document.createElement("div");
  optHead.className = "card-head";
  const optTitleWrap = document.createElement("div");
  const oh3 = document.createElement("h3");
  oh3.textContent = "Step 2 · Options";
  optTitleWrap.append(oh3);

  const optHeadActs = document.createElement("div");
  optHeadActs.className = "action-row";
  const hasStatusQuo = allOpts.some((o) => /stay|nothing|current|wait/i.test(o.title));
  if (!hasStatusQuo) {
    const sqBtn = document.createElement("button");
    sqBtn.type = "button";
    sqBtn.className = "btn btn-ghost btn-sm";
    sqBtn.textContent = "+ Stay as-is";
    sqBtn.addEventListener("click", async () => {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options`, {
        method: "POST",
        body: { title: "Stay as-is / Do nothing for now" },
      });
      setCurrentBundle(data.decision, data.analysis);
      appHooks.renderWorkbench();
    });
    optHeadActs.append(sqBtn);
  }
  const genOptBtn = document.createElement("button");
  genOptBtn.type = "button";
  genOptBtn.className = "btn btn-ai btn-sm";
  genOptBtn.disabled = isGenOpts;
  setLabelWithRobotIcon(genOptBtn, isGenOpts ? "Drafting..." : allOpts.length === 0 ? "Suggest Options" : "Suggest More");
  genOptBtn.addEventListener("click", () => {
    generateOptionsForDecision(dec, { count: allOpts.length === 0 ? 3 : 2 });
  });
  optHeadActs.append(genOptBtn);
  optHead.append(optTitleWrap, optHeadActs);
  optCard.append(optHead);

  if (isGenOpts && allOpts.length === 0) {
    optCard.append(
      makeGeneratingCard(
        "Drafting starter options from your question & notes…",
        "You'll be able to edit, delete, or add your own in a moment.",
      ),
    );
  }

  const renderQuickOptRow = (opt) => {
    const isEliminated = opt.status === "eliminated";
    const row = document.createElement("div");
    row.className = `option-item${isEliminated ? " eliminated" : ""}`;
    if (!isEliminated && state.editingOptionId === opt.id) {
      const editForm = makeForm("stack-sm");
      const titleEdit = makeTextarea("Option description", 2, "tb-autogrow");
      titleEdit.value = opt.title || "";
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
      editForm.append(titleEdit, editActs);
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
            body: { title: nextTitle },
          });
          state.editingOptionId = "";
          setCurrentBundle(data.decision, data.analysis);
          appHooks.renderWorkbench();
        } catch (err) {
          saveBtn.disabled = false;
          showToast(err.message || "Could not update option.");
        }
      });
      row.append(editForm);
      return row;
    }

    const body = document.createElement("div");
    body.className = "item-body";
    const titleWrap = document.createElement("div");
    titleWrap.className = "inline-row";
    const t = document.createElement("span");
    t.className = "item-title";
    t.textContent = opt.title;
    titleWrap.append(t);
    if (isEliminated) {
      const elimBadge = document.createElement("span");
      elimBadge.className = "badge";
      elimBadge.textContent = "Ruled out";
      titleWrap.append(elimBadge);
    }
    body.append(titleWrap);
    if (opt.summary) {
      const s = document.createElement("p");
      s.className = "muted tiny";
      s.textContent = opt.summary;
      body.append(s);
    }

    const foot = document.createElement("div");
    foot.className = "item-foot";
    const footActions = document.createElement("div");
    footActions.className = "item-foot-actions";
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
      footActions.append(restoreBtn);
    } else {
      if (!opt.summary) {
        const isRefiningThis = state.refiningOptionId === opt.id;
        const refineBtn = document.createElement("button");
        refineBtn.type = "button";
        refineBtn.className = "btn btn-ai btn-sm";
        refineBtn.disabled = isRefiningThis;
        setLabelWithRobotIcon(refineBtn, isRefiningThis ? "Refining..." : "Refine");
        refineBtn.title = "Shape title and add a concrete summary with AI";
        refineBtn.addEventListener("click", () => refineExistingOption(dec, opt.id));
        footActions.append(refineBtn);
      }

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-secondary btn-sm";
      editBtn.setAttribute("aria-label", `Edit ${opt.title}`);
      const editSpan = document.createElement("span");
      editSpan.textContent = "Edit";
      editBtn.append(editSpan);
      editBtn.addEventListener("click", () => {
        state.editingOptionId = opt.id;
        appHooks.renderWorkbench();
      });

      const elimBtn = document.createElement("button");
      elimBtn.type = "button";
      elimBtn.className = "btn btn-secondary btn-sm";
      elimBtn.setAttribute("aria-label", `Rule out ${opt.title}`);
      const elimSpan = document.createElement("span");
      elimSpan.textContent = "Rule out";
      elimBtn.append(elimSpan);
      elimBtn.addEventListener("click", async () => {
        elimBtn.disabled = true;
        try {
          if (state.editingOptionId === opt.id) state.editingOptionId = "";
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
      footActions.append(editBtn, elimBtn);
    }

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger-ghost btn-sm";
    delBtn.setAttribute("aria-label", `Delete ${opt.title}`);
    const delSpan = document.createElement("span");
    delSpan.textContent = "Delete";
    delBtn.append(delSpan);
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
    foot.append(footActions, delBtn);
    row.append(body, foot);
    return row;
  };

  const activeOpts = allOpts.filter((o) => o.status !== "eliminated");
  const eliminatedOpts = allOpts.filter((o) => o.status === "eliminated");
  if (activeOpts.length > 0) {
    const optList = document.createElement("div");
    optList.className = "stack-sm";
    for (const opt of activeOpts) optList.append(renderQuickOptRow(opt));
    optCard.append(optList);
  }
  if (eliminatedOpts.length > 0) {
    const elimGroup = document.createElement("div");
    elimGroup.className = "eliminated-options-group stack-sm";
    const elimLabel = document.createElement("span");
    elimLabel.className = "eyebrow";
    elimLabel.textContent = `Ruled Out (${eliminatedOpts.length})`;
    elimGroup.append(elimLabel);
    for (const opt of eliminatedOpts) elimGroup.append(renderQuickOptRow(opt));
    optCard.append(elimGroup);
  }

  const addOptForm = makeForm("textarea-add-form");
  const optInput = makeTextarea(allOpts.length === 0 ? "Add an option..." : "Add another option...", 2, "tb-autogrow");
  const optFoot = document.createElement("div");
  optFoot.className = "textarea-add-foot";
  const isRefiningNew = state.refiningOptionFor === dec.id;
  const refineOptBtn = document.createElement("button");
  refineOptBtn.type = "button";
  refineOptBtn.className = "btn btn-ai btn-sm";
  refineOptBtn.disabled = isRefiningNew;
  setLabelWithRobotIcon(refineOptBtn, isRefiningNew ? "Refining..." : "Refine & Add");
  refineOptBtn.title = "Shape your rough idea into a clear option and summary with AI";
  const optBtn = document.createElement("button");
  optBtn.type = "submit";
  optBtn.className = "btn btn-secondary btn-sm";
  optBtn.disabled = isRefiningNew;
  optBtn.textContent = "+ Add Option";
  optFoot.append(refineOptBtn, optBtn);
  addOptForm.append(optInput, optFoot);
  refineOptBtn.addEventListener("click", async () => {
    const raw = optInput.value.trim();
    if (!raw) {
      optInput.focus();
      return;
    }
    refineOptBtn.disabled = true;
    optBtn.disabled = true;
    setLabelWithRobotIcon(refineOptBtn, "Refining...");
    const ok = await refineAndAddOption(dec, raw);
    if (!ok) {
      refineOptBtn.disabled = false;
      optBtn.disabled = false;
      setLabelWithRobotIcon(refineOptBtn, "Refine & Add");
    }
  });
  optInput.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      addOptForm.requestSubmit();
    }
  });
  addOptForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = optInput.value.trim();
    if (!val) {
      optInput.focus();
      return;
    }
    optBtn.disabled = true;
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options`, {
        method: "POST",
        body: { title: val },
      });
      setCurrentBundle(data.decision, data.analysis);
      appHooks.renderWorkbench();
    } catch (err) {
      optBtn.disabled = false;
      showToast(err.message || "Could not add option.");
    }
  });
  optCard.append(addOptForm);
  container.append(optCard);

  // Compact Key Factors Card (Manual-first, adviser on-demand)
  const critCard = document.createElement("div");
  critCard.className = "card";
  const critHead = document.createElement("div");
  critHead.className = "card-head";
  const critTitleWrap = document.createElement("div");
  const ch3 = document.createElement("h3");
  ch3.textContent = "Key Factors";
  critTitleWrap.append(ch3);
  const genCritBtn = document.createElement("button");
  genCritBtn.type = "button";
  genCritBtn.className = "btn btn-ai btn-sm";
  genCritBtn.disabled = isGenCrits;
  setLabelWithRobotIcon(genCritBtn, isGenCrits ? "Drafting..." : allCrits.length === 0 ? "Suggest Factors" : "Suggest More");
  genCritBtn.addEventListener("click", () => {
    generatePrioritiesForDecision(dec, { count: allCrits.length === 0 ? 3 : 2 });
  });
  critHead.append(critTitleWrap, genCritBtn);
  critCard.append(critHead);

  if (isGenCrits && allCrits.length === 0) {
    critCard.append(
      makeGeneratingCard(
        "Drafting key factors from your options…",
        "Delete any that don't fit or add your own below.",
      ),
    );
  }

  if (allCrits.length > 0) {
    const pillsRow = document.createElement("div");
    pillsRow.className = "action-row";
    for (const c of allCrits) {
      const pill = document.createElement("span");
      pill.className = "badge";
      const lbl = document.createElement("span");
      lbl.textContent = c.name;
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "btn-chip-close btn-icon-danger";
      rm.setAttribute("aria-label", `Remove ${c.name}`);
      rm.append(makeUiIcon("close", "ui-icon-sm"));
      rm.addEventListener("click", async () => {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(c.id)}`, {
          method: "DELETE",
        });
        setCurrentBundle(data.decision, data.analysis);
        appHooks.renderWorkbench();
      });
      pill.append(lbl, rm);
      pillsRow.append(pill);
    }
    critCard.append(pillsRow);
  }

  const addCritForm = makeForm("textarea-add-form");
  const critIn = makeTextarea(allCrits.length === 0 ? "Add a key factor..." : "Add another factor...", 2, "tb-autogrow");
  const critFoot = document.createElement("div");
  critFoot.className = "textarea-add-foot";
  const critBtn = document.createElement("button");
  critBtn.type = "submit";
  critBtn.className = "btn btn-secondary btn-sm";
  critBtn.textContent = "+ Add Factor";
  critFoot.append(critBtn);
  addCritForm.append(critIn, critFoot);
  critIn.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      addCritForm.requestSubmit();
    }
  });
  addCritForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = critIn.value.trim();
    if (!val) {
      critIn.focus();
      return;
    }
    critBtn.disabled = true;
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria`, {
        method: "POST",
        body: { name: val, weight: 4 },
      });
      setCurrentBundle(data.decision, data.analysis);
      appHooks.renderWorkbench();
    } catch (err) {
      critBtn.disabled = false;
      showToast(err.message || "Could not add factor.");
    }
  });
  critCard.append(addCritForm);
  container.append(critCard);

  renderOneCriterionScorer(container, dec, { quickScale: true, autoDraft: false });
  renderStandingsCard(container, dec, analysis);
  renderGutCheckCard(container, dec);
}
