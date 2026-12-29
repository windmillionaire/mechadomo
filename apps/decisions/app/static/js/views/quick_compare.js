/* Decisions — Quick Mode Step 2: Compare & Gut-Check View */

import { showToast } from "toolbox-ui";
import {
  api,
  generateOptionsForDecision,
  generatePrioritiesForDecision,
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
  oh3.textContent = "Step 2 · Options (Keep to 2–4)";
  const osub = document.createElement("p");
  osub.className = "muted tiny";
  osub.textContent = "Enter the options you're weighing, or ask the adviser to suggest some.";
  optTitleWrap.append(oh3, osub);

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

  if (allOpts.length > 0) {
    const optList = document.createElement("div");
    optList.className = "stack-sm";
    for (const opt of allOpts) {
      const row = document.createElement("div");
      row.className = "option-item";
      if (state.editingOptionId === opt.id) {
        const editForm = makeForm("stack-sm");
        const titleEdit = makeTextarea("Option description", 2);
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
        optList.append(row);
        continue;
      }

      const rHead = document.createElement("div");
      rHead.className = "item-head";
      const t = document.createElement("span");
      t.className = "item-title";
      t.textContent = opt.title;
      const right = document.createElement("div");
      right.className = "inline-row";
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => {
        state.editingOptionId = opt.id;
        appHooks.renderWorkbench();
      });
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-danger";
      delBtn.setAttribute("aria-label", `Remove ${opt.title}`);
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
      right.append(editBtn, delBtn);
      rHead.append(t, right);
      row.append(rHead);
      optList.append(row);
    }
    optCard.append(optList);
  }

  const addOptForm = makeForm("textarea-add-form");
  const optInput = makeTextarea(allOpts.length === 0 ? "Add an option..." : "Add another option...", 2);
  const optFoot = document.createElement("div");
  optFoot.className = "textarea-add-foot";
  const optHint = document.createElement("span");
  optHint.className = "muted tiny";
  optHint.textContent = "Cmd/Ctrl + Enter to add";
  const optBtn = document.createElement("button");
  optBtn.type = "submit";
  optBtn.className = "btn btn-secondary btn-sm";
  optBtn.textContent = "+ Add Option";
  optFoot.append(optHint, optBtn);
  addOptForm.append(optInput, optFoot);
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
  ch3.textContent = "What Actually Matters? (1–3 Key Factors)";
  const csub = document.createElement("p");
  csub.className = "muted tiny";
  csub.textContent = "Add the 1–3 factors that matter most, or ask the adviser to suggest them.";
  critTitleWrap.append(ch3, csub);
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
  const critIn = makeTextarea(allCrits.length === 0 ? "Add a key factor..." : "Add another factor...", 2);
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
