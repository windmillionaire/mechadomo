import { closeDialog, disableAutofill, openDialog } from "toolbox-ui";
import { formatMoney } from "../dates.js";
import { makeUiIcon } from "../travel_utils.js";
import { apiJson } from "./api.js";
import { consumeSsePost } from "./chat.js";
import { modelSelect, showToast } from "./dom.js";
import { createScreenshotExtractor } from "./extractor.js";
import { setMobilePanel } from "./layout.js";
import { BOOT, setCurrencySelectValue, state } from "./state.js";
import { loadTrips, renderUploads } from "./workspace.js";

const tripDialog = document.getElementById("trip-dialog");
const tripForm = document.getElementById("trip-form");
const artifactDialog = document.getElementById("artifact-dialog");
const artTemplateSelect = document.getElementById("art-template-select");
const artTemplateDesc = document.getElementById("art-template-desc");
const artLegSelect = document.getElementById("art-leg-select");
const optionDialog = document.getElementById("option-dialog");

let editingTripId = "";
let refiningArtifact = null;
let optionDialogCtx = { artifact: null, option: null, groupId: "", item: null };
let optExtractor = null;

const dialogHandlers = {
  renderBoardPane: () => {},
  createStarterChecklist: () => {},
};

export function configureTripBoardDialogs(handlers = {}) {
  Object.assign(dialogHandlers, handlers);
}

// ── New / Edit Trip Dialog ──────────────────────────────────────────────

export async function openTripDialog(existingTrip = null) {
  editingTripId = existingTrip?.id || "";
  document.getElementById("trip-dialog-title").textContent = existingTrip ? "Trip Settings & Access" : "New Trip";
  document.getElementById("trip-title-input").value = existingTrip?.title || "";
  document.getElementById("trip-origin-input").value = existingTrip?.home_origin || "";
  document.getElementById("trip-stage-select").value = existingTrip?.current_stage || "destinations";
  document.getElementById("trip-budget-input").value = existingTrip?.budget_notes || "";
  document.getElementById("trip-desc-input").value = existingTrip?.description || "";

  const checklist = document.getElementById("trip-members-checklist");
  checklist.replaceChildren("Loading allowlist…");
  openDialog(tripDialog, { initialFocus: "#trip-title-input" });

  try {
    const { entries } = await apiJson("/api/allowlist");
    const assigned = new Set((existingTrip?.members || []).map((m) => m.email));
    checklist.replaceChildren();
    const membersOnly = entries.filter((e) => e.role !== "admin");
    if (!membersOnly.length) {
      const p = document.createElement("div");
      p.className = "muted-small";
      const rawWake = String(state.me?.suite?.wake_origin ?? BOOT.wakeOrigin ?? "").trim().replace(/\/+$/, "");
      const wakeOrigin = /^https?:\/\//i.test(rawWake) ? rawWake : "";
      if (wakeOrigin) {
        p.append(document.createTextNode("No non-admin members in the app allowlist yet (manage members at "));
        const link = document.createElement("a");
        link.className = "inline-icon-link";
        link.href = `${wakeOrigin}/admin`;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        const linkLbl = document.createElement("span");
        linkLbl.textContent = "Wake Hub Admin";
        link.append(linkLbl, makeUiIcon("arrow-up-right"));
        p.append(link, document.createTextNode(")."));
      } else {
        p.textContent = "No non-admin members in the app allowlist yet (add members via ./setup.sh users or .env).";
      }
      checklist.append(p);
      return;
    }
    for (const entry of membersOnly) {
      const row = document.createElement("label");
      row.className = "member-check-row";
      const cb = document.createElement("input");
      disableAutofill(cb);
      cb.type = "checkbox";
      cb.name = "member_email";
      cb.value = entry.email;
      cb.checked = assigned.has(entry.email);
      const span = document.createElement("span");
      span.textContent = entry.name ? `${entry.name} (${entry.email})` : `${entry.email} (not signed in yet)`;
      row.append(cb, span);
      checklist.append(row);
    }
  } catch (err) {
    checklist.textContent = err.message;
  }
}

// ── Generate / Refine Artifact Dialog ───────────────────────────────────

function updateArtTemplateMeta() {
  const templates = state.me?.templates || [];
  const meta = templates.find((t) => t.id === artTemplateSelect.value);
  artTemplateDesc.textContent = meta?.description || "";
  document.getElementById("art-count-wrap").hidden = ["day_plan_proposal", "prep_checklist"].includes(artTemplateSelect.value);
  const starterBox = document.getElementById("art-starter-checklist-box");
  if (starterBox) {
    starterBox.hidden = Boolean(refiningArtifact) || artTemplateSelect.value !== "prep_checklist";
  }
}

export function openArtifactDialog({ stage = state.activeStage, templateType = "", artifact = null } = {}) {
  refiningArtifact = artifact;
  const templates = state.me?.templates || [];
  artTemplateSelect.replaceChildren();
  for (const t of templates) {
    const opt = new Option(`${t.label} (${t.stage})`, t.id);
    artTemplateSelect.append(opt);
  }
  const chosen = artifact?.template_type || templateType || templates.find((t) => t.stage === stage)?.id || templates[0]?.id || "";
  artTemplateSelect.value = chosen;
  artTemplateSelect.disabled = Boolean(artifact);
  updateArtTemplateMeta();

  artLegSelect.replaceChildren(new Option("All / Trip-wide", ""));
  for (const leg of state.tripDetail?.legs || []) {
    artLegSelect.append(new Option(leg.name, leg.id));
  }
  artLegSelect.value = artifact?.leg_id || "";

  document.getElementById("artifact-dialog-title").textContent = artifact ? `Refine "${artifact.title}"` : "Generate Travel Board";
  document.getElementById("artifact-dialog-subtitle").textContent = artifact
    ? "Updates this board in place while preserving participant comments & approvals on unchanged options."
    : "Choose a structured template and constraints. The AI will research and populate the board.";
  const artSubmitLabel = document.getElementById("art-submit-label");
  if (artSubmitLabel) artSubmitLabel.textContent = artifact ? "Refine with AI" : "Generate with AI";
  document.getElementById("art-focus-input").value = "";
  openDialog(artifactDialog, { initialFocus: "#art-template-select" });
}

// ── Manual Add / Edit Option & Checklist Item Dialog ────────────────────

export function openManualOptionDialog(artifact, { option = null, groupId = "", item = null } = {}) {
  optionDialogCtx = { artifact, option, groupId, item };
  const tpl = artifact.template_type;
  const isChecklist = tpl === "prep_checklist";
  const isEdit = Boolean(option || item);

  document.getElementById("option-dialog-title").textContent = isChecklist
    ? (isEdit ? "Edit Checklist Item" : `Add Item to "${artifact.title}"`)
    : (isEdit ? `Edit Option in "${artifact.title}"` : `Add Option to "${artifact.title}"`);
  document.getElementById("opt-submit-btn").textContent = isEdit
    ? "Save Changes"
    : (isChecklist ? "Add Item" : "Add to Board");

  const subLabels = {
    prep_checklist: "Timing / due (optional)",
    destination_comparison: "Country / region",
    route_options: "Pacing (e.g. Balanced, Relaxed)",
    flight_transit_matrix: "Carrier / airline / transit",
    stay_comparison: "Neighborhood / area",
  };
  document.getElementById("opt-sub-label").textContent = subLabels[tpl] || "Subtitle / location / carrier";

  const groupWrap = document.getElementById("opt-group-wrap");
  const groupSel = document.getElementById("opt-group-select");
  groupWrap.hidden = !isChecklist;
  if (isChecklist) {
    const groups = artifact.data?.groups || [];
    groupSel.replaceChildren();
    if (groups.length) {
      for (const g of groups) groupSel.append(new Option(g.name || g.id, g.id));
    } else {
      groupSel.append(new Option("Added Items", "grp-custom"));
    }
    groupSel.value = groupId || groups[0]?.id || "grp-custom";
  }

  const priceWrap = document.getElementById("opt-price-wrap");
  priceWrap.hidden = isChecklist || tpl === "route_options";

  if (isChecklist) {
    document.getElementById("opt-name-input").value = item?.text || "";
    document.getElementById("opt-sub-input").value = item?.due_timing || "";
    document.getElementById("opt-price-input").value = "";
    document.getElementById("opt-url-input").value = item?.link || "";
    document.getElementById("opt-notes-input").value = item?.notes || "";
  } else {
    document.getElementById("opt-name-input").value = option?.name || option?.title || option?.route_label || "";
    document.getElementById("opt-sub-input").value =
      option?.country || option?.pacing || option?.carrier || option?.neighborhood || "";
    let initPrice = "";
    if (tpl === "destination_comparison") {
      const m = String(option?.estimated_budget_pp || "").match(/^\s*\$?\s*(\d+(?:\.\d+)?)\s*$/);
      initPrice = m ? m[1] : "";
    } else if (tpl === "flight_transit_matrix") {
      initPrice = option?.estimated_price ?? "";
    } else if (tpl === "stay_comparison") {
      initPrice = option?.nightly_rate ?? "";
    } else {
      initPrice = option?.estimated_cost ?? "";
    }
    document.getElementById("opt-price-input").value = initPrice;
    setCurrencySelectValue(document.getElementById("opt-currency-select"), option?.currency || "USD");
    document.getElementById("opt-url-input").value = option?.booking_url || option?.links?.[0]?.url || "";
    document.getElementById("opt-notes-input").value =
      option?.tagline || option?.summary || option?.why_go || option?.notes || "";
  }
  optExtractor?.reset();
  optExtractor?.setMode(isEdit ? "manual" : "autofill");
  openDialog(optionDialog, {
    initialFocus: isEdit ? "#opt-name-input" : "#opt-snippet-input",
  });
}

// ── Event Binding ───────────────────────────────────────────────────────

export function initTripAndBoardDialogs() {
  optExtractor = createScreenshotExtractor({
    dialog: optionDialog,
    prefix: "opt",
    primaryInputEl: document.getElementById("opt-name-input"),
    snippetInputEl: document.getElementById("opt-snippet-input"),
    snippetBtnEl: document.getElementById("opt-extract-text-btn"),
    saveBtnEl: document.getElementById("opt-submit-btn"),
    target: "option",
    getStage: () => optionDialogCtx.artifact?.stage || state.activeStage,
    getTemplateType: () => optionDialogCtx.artifact?.template_type || "",
    getExistingTitle: () => document.getElementById("opt-name-input").value.trim(),
    onUploadsUpdated: renderUploads,
    onExtracted(ext) {
      const filled = [];
      const nameEl = document.getElementById("opt-name-input");
      const subEl = document.getElementById("opt-sub-input");
      const priceWrap = document.getElementById("opt-price-wrap");
      const priceEl = document.getElementById("opt-price-input");
      const curEl = document.getElementById("opt-currency-select");
      const urlEl = document.getElementById("opt-url-input");
      const notesEl = document.getElementById("opt-notes-input");

      if (ext.title && !nameEl.value.trim()) {
        nameEl.value = ext.title;
        filled.push({ el: nameEl, label: "Name" });
      }
      const subVal = ext.subtitle || ext.location || "";
      if (subVal && !subEl.value.trim()) {
        subEl.value = subVal;
        filled.push({ el: subEl, label: "Subtitle" });
      }
      if (!priceWrap.hidden && ext.estimated_cost !== null && ext.estimated_cost !== undefined) {
        priceEl.value = String(ext.estimated_cost);
        filled.push({ el: priceEl, label: "Price" });
      }
      if (!priceWrap.hidden && ext.currency) {
        setCurrencySelectValue(curEl, ext.currency);
        filled.push({ el: curEl, label: "Currency" });
      }
      if (ext.booking_url && !urlEl.value.trim()) {
        urlEl.value = ext.booking_url;
        filled.push({ el: urlEl, label: "URL" });
      }
      const noteBits = [];
      if (ext.location && ext.location !== subVal && !(ext.notes || "").includes(ext.location)) {
        noteBits.push(ext.location);
      }
      if (ext.notes) noteBits.push(ext.notes);
      const noteText = noteBits.join(" · ").slice(0, 400);
      if (noteText) {
        const existing = notesEl.value.trim();
        if (!existing) {
          notesEl.value = noteText;
          filled.push({ el: notesEl, label: "Notes" });
        } else if (!existing.includes(noteText)) {
          notesEl.value = `${noteText} · ${existing}`.slice(0, 400);
          filled.push({ el: notesEl, label: "Notes" });
        }
      }
      return filled;
    },
  });

  tripDialog.addEventListener("close", async () => {
    const rv = tripDialog.returnValue;
    tripDialog.returnValue = "";
    if (rv !== "save") return;
    const memberEmails = Array.from(tripForm.querySelectorAll('input[name="member_email"]:checked')).map((el) => el.value);
    const payload = {
      title: document.getElementById("trip-title-input").value.trim(),
      home_origin: document.getElementById("trip-origin-input").value.trim(),
      current_stage: document.getElementById("trip-stage-select").value,
      budget_notes: document.getElementById("trip-budget-input").value.trim(),
      description: document.getElementById("trip-desc-input").value.trim(),
      member_emails: memberEmails,
    };
    if (!payload.title) return;
    try {
      if (editingTripId) {
        await apiJson(`/api/trips/${encodeURIComponent(editingTripId)}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        await loadTrips(editingTripId);
        showToast("Trip updated.");
      } else {
        const res = await apiJson("/api/trips", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        await loadTrips(res.trip.id);
        showToast("Trip created.");
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  artTemplateSelect.addEventListener("change", updateArtTemplateMeta);

  for (const presetBtn of document.querySelectorAll("[data-checklist-preset]")) {
    presetBtn.addEventListener("click", () => {
      const presetKey = presetBtn.dataset.checklistPreset;
      if (!presetKey) return;
      closeDialog(artifactDialog, "cancel");
      dialogHandlers.createStarterChecklist(presetKey);
    });
  }

  artifactDialog.addEventListener("close", async () => {
    const rv = artifactDialog.returnValue;
    artifactDialog.returnValue = "";
    if (rv !== "generate" || !state.activeTripId) return;
    const body = {
      template_type: artTemplateSelect.value,
      stage: refiningArtifact ? refiningArtifact.stage : state.activeStage,
      leg_id: artLegSelect.value,
      artifact_id: refiningArtifact ? refiningArtifact.id : "",
      option_count: Number(document.getElementById("art-count-select").value || 4),
      focus: document.getElementById("art-focus-input").value.trim(),
      model: modelSelect.value || null,
    };
    setMobilePanel("chat");
    try {
      await consumeSsePost(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/generate`, body);
    } catch (err) {
      showToast(err.message);
    }
  });

  optionDialog.addEventListener("close", async () => {
    const rv = optionDialog.returnValue;
    optionDialog.returnValue = "";
    optExtractor?.reset();
    const { artifact: art, option: existingOpt, groupId: origGroupId, item: existingItem } = optionDialogCtx;
    if (rv !== "save" || !art || !state.activeTripId) return;
    const name = document.getElementById("opt-name-input").value.trim();
    if (!name) return;
    const sub = document.getElementById("opt-sub-input").value.trim();
    const priceRaw = document.getElementById("opt-price-input").value;
    const price = priceRaw !== "" ? Number(priceRaw) : null;
    const currency = document.getElementById("opt-currency-select").value || "USD";
    const url = document.getElementById("opt-url-input").value.trim();
    const notes = document.getElementById("opt-notes-input").value.trim();

    const nextData = structuredClone(art.data || {});
    const tpl = art.template_type;
    const isEdit = Boolean(existingOpt || existingItem);

    if (tpl === "prep_checklist") {
      nextData.groups = nextData.groups || [];
      const targetGroupId = document.getElementById("opt-group-select").value || "grp-custom";
      let targetGroup = nextData.groups.find((g) => g.id === targetGroupId);
      if (!targetGroup) {
        targetGroup = { id: targetGroupId, name: "Added Items", items: [] };
        nextData.groups.push(targetGroup);
      }
      targetGroup.items = targetGroup.items || [];
      if (existingItem) {
        const updated = { ...existingItem, text: name, due_timing: sub, notes, link: url };
        if (origGroupId && origGroupId !== targetGroupId) {
          const oldGrp = nextData.groups.find((g) => g.id === origGroupId);
          if (oldGrp) oldGrp.items = (oldGrp.items || []).filter((it) => it.id !== existingItem.id);
          targetGroup.items.push(updated);
        } else {
          const idx = targetGroup.items.findIndex((it) => it.id === existingItem.id);
          if (idx >= 0) targetGroup.items[idx] = updated;
          else targetGroup.items.push(updated);
        }
      } else {
        const id = `manual-${Date.now().toString(36)}`;
        targetGroup.items.push({ id, text: name, due_timing: sub, checked: false, notes, link: url });
      }
    } else {
      nextData.options = nextData.options || [];
      const buildUpdatedFields = (base = {}) => {
        if (tpl === "destination_comparison") {
          const nextBudget = price !== null
            ? (formatMoney(price, currency) || `${currency} ${price}`)
            : (base.estimated_budget_pp || "");
          const nextLinks = url
            ? [{ label: base.links?.[0]?.label || "Link", url }, ...(base.links || []).slice(1)]
            : (base.links || []).slice(1);
          return { ...base, name, country: sub, tagline: notes, estimated_budget_pp: nextBudget, currency, links: nextLinks };
        }
        if (tpl === "route_options") {
          return { ...base, title: name, pacing: sub, summary: notes, legs: base.legs || [] };
        }
        if (tpl === "flight_transit_matrix") {
          return { ...base, route_label: name, carrier: sub, estimated_price: price, currency, booking_url: url, notes };
        }
        if (tpl === "stay_comparison") {
          return { ...base, name, neighborhood: sub, nightly_rate: price, currency, booking_url: url, notes };
        }
        return { ...base, name, neighborhood: sub, estimated_cost: price, currency, booking_url: url, why_go: notes };
      };

      if (existingOpt) {
        const idx = nextData.options.findIndex((o) => o.id === existingOpt.id);
        if (idx >= 0) nextData.options[idx] = buildUpdatedFields(nextData.options[idx]);
        else nextData.options.push(buildUpdatedFields({ id: existingOpt.id }));
      } else {
        const id = `manual-${Date.now().toString(36)}`;
        nextData.options.push(buildUpdatedFields({ id }));
      }
    }

    try {
      const res = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/${encodeURIComponent(art.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ data: nextData }),
      });
      const idx = state.tripDetail.artifacts.findIndex((a) => a.id === art.id);
      if (idx >= 0) state.tripDetail.artifacts[idx] = res.artifact;
      dialogHandlers.renderBoardPane();
      showToast(isEdit ? "Changes saved." : (tpl === "prep_checklist" ? "Checklist item added." : "Option added."));
    } catch (err) {
      showToast(err.message);
    }
  });
}
