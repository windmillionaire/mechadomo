/* Decisions — Worries Jar Modal: Parking Lot & Blind-Spot Capture */

import { ariaNotify, closeDialog, createCardActions, openDialog, showToast, tbIcon } from "toolbox-ui";
import { api, refreshDecisions, setCurrentBundle } from "../api.js";
import { $, makeDisclosureSummary, makeForm, makeInput, setCountBadge } from "../dom.js";
import { appHooks, state } from "../state.js";

/** @type {Record<string, { label: string, badgeClass: string, tone: string }>} */
export const PARKED_KIND_META = {
  worry: { label: "Worry", badgeClass: "badge-warm", tone: "warm" },
  unknown: { label: "Unknown", badgeClass: "badge-accent", tone: "accent" },
  constraint: { label: "Constraint", badgeClass: "badge-danger", tone: "danger" },
};

/**
 * Derive a concise criterion name from a parked thought slip.
 * @param {string} rawText
 * @returns {string}
 */
export function derivePriorityNameFromSlip(rawText) {
  const clean = String(rawText || "").replace(/\s+/g, " ").trim();
  if (!clean) return "Parked consideration";
  const firstClause = clean.split(/[?.:;\n]/)[0].trim();
  const base = firstClause.length >= 6 ? firstClause : clean;
  return base.slice(0, 60).trim();
}

/**
 * Apply an updated decision bundle while preserving the user's current step.
 * @param {string} decId
 * @param {any} data
 */
function applyParkedBundle(decId, data) {
  if (state.currentDecision?.id === decId && data?.decision) {
    const keepStep = state.currentDecision.current_step;
    setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
  }
}

/**
 * Sync the header Worries Jar button and live open-count badge.
 * @param {any} dec
 */
export function syncWorriesJarHeader(dec) {
  const openCount = dec ? (dec.parked || []).filter((p) => !p.resolved).length : 0;
  for (const id of ["dec-worries-count", "worries-jar-dialog-count"]) {
    const countEl = $(id);
    if (!countEl) continue;
    setCountBadge(countEl, openCount);
    countEl.hidden = openCount === 0;
  }
}

/**
 * Wire the native Worries Jar <dialog> close lifecycle.
 */
export function initWorriesJarDialog() {
  const dlg = /** @type {HTMLDialogElement | null} */ ($("worries-jar-dialog"));
  if (!dlg) return;
  dlg.addEventListener("close", () => {
    dlg.returnValue = "";
    state.worriesJarOpen = false;
    syncWorriesJarHeader(state.currentDecision);
  });
}

/**
 * Open the Worries Jar modal for the active decision.
 * @param {any} dec
 */
export function openWorriesJarDialog(dec) {
  const dlg = /** @type {HTMLDialogElement | null} */ ($("worries-jar-dialog"));
  if (!dlg || !dec) return;
  state.worriesJarOpen = true;
  renderWorriesJarBody(dec, { force: true });
  openDialog(dlg, { initialFocus: `#jar-input-${dec.id}` });
}

/**
 * Close the Worries Jar modal if open and clear its contents.
 */
export function closeWorriesJarDialog() {
  state.worriesJarOpen = false;
  const dlg = /** @type {HTMLDialogElement | null} */ ($("worries-jar-dialog"));
  if (dlg?.open) closeDialog(dlg);
  const formSlot = $("worries-jar-form-slot");
  if (formSlot) formSlot.replaceChildren();
  const body = $("worries-jar-body");
  if (body) body.replaceChildren();
  syncWorriesJarHeader(state.currentDecision);
}

/**
 * Park a blind-spot consideration from Guided Step 6 into the Worries Jar.
 * @param {any} dec
 * @param {{ kind?: string, text: string }} item
 */
export async function parkThoughtFromGuide(dec, item) {
  const text = String(item?.text || "").trim();
  if (!dec || !text) return;
  const kind = PARKED_KIND_META[item?.kind || ""] ? item.kind : "worry";
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/parked`, {
      method: "POST",
      body: { kind, text },
    });
    applyParkedBundle(dec.id, data);
    refreshDecisions().catch(() => {});
    appHooks.renderWorkbench();
    ariaNotify("Parked thought added to Worries Jar.");
  } catch (err) {
    showToast(err.message || "Could not park thought.", { tone: "danger" });
  }
}

/**
 * Build a single parked thought slip card.
 * @param {any} dec
 * @param {any} slip
 * @returns {HTMLElement}
 */
function buildWorrySlipCard(dec, slip) {
  const meta = PARKED_KIND_META[slip.kind] || PARKED_KIND_META.worry;
  const card = document.createElement("article");
  card.className = `worry-slip${slip.resolved ? " settled" : ""}`;

  const toggleSettled = async (btn) => {
    if (btn) btn.disabled = true;
    try {
      const data = await api(
        `/api/decisions/${encodeURIComponent(dec.id)}/parked/${encodeURIComponent(slip.id)}`,
        { method: "PATCH", body: { resolved: !slip.resolved } },
      );
      applyParkedBundle(dec.id, data);
      refreshDecisions().catch(() => {});
      renderWorriesJarBody(state.currentDecision || data.decision, { force: true });
      ariaNotify(slip.resolved ? "Slip reopened." : "Slip marked settled.");
    } catch (err) {
      if (btn) btn.disabled = false;
      showToast(err.message || "Could not update slip.", { tone: "danger" });
    }
  };

  const bodyRow = document.createElement("div");
  bodyRow.className = "slip-body";

  const settleBtn = document.createElement("button");
  settleBtn.type = "button";
  settleBtn.className = "slip-check-btn";
  settleBtn.setAttribute("aria-pressed", String(Boolean(slip.resolved)));
  settleBtn.setAttribute(
    "aria-label",
    `${slip.resolved ? "Reopen" : "Mark settled"}: ${slip.text}`,
  );
  settleBtn.title = slip.resolved ? "Reopen" : "Mark settled";
  const ring = document.createElement("span");
  ring.className = "slip-check-ring";
  ring.setAttribute("aria-hidden", "true");
  if (slip.resolved) {
    ring.append(tbIcon("check", "sm"));
  }
  settleBtn.append(ring);
  settleBtn.addEventListener("click", () => {
    void toggleSettled(settleBtn);
  });

  const mainCol = document.createElement("div");
  mainCol.className = "slip-main";

  const textEl = document.createElement("p");
  textEl.className = "slip-text";
  textEl.textContent = slip.text;

  const metaRow = document.createElement("div");
  metaRow.className = "slip-meta";

  const badge = document.createElement("span");
  badge.className = `badge ${meta.badgeClass}`;
  badge.dataset.tone = meta.tone;
  const dot = document.createElement("span");
  dot.className = "badge-dot";
  dot.setAttribute("aria-hidden", "true");
  const badgeTxt = document.createElement("span");
  badgeTxt.textContent = meta.label;
  badge.append(dot, badgeTxt);
  metaRow.append(badge);

  mainCol.append(textEl, metaRow);
  bodyRow.append(settleBtn, mainCol);

  let deleting = false;
  /** @type {import("toolbox-ui").CardPrimaryAction[]} */
  const slipActions = [];

  if (!slip.resolved) {
    slipActions.push({
      label: "Priority",
      icon: "plus",
      variant: "primary",
      title: "Promote to priority",
      ariaLabel: `Promote to priority: ${slip.text}`,
      onClick: async (_ev, promoteBtn) => {
        promoteBtn.disabled = true;
        try {
          const cur = state.currentDecision?.id === dec.id ? state.currentDecision : dec;
          const critName = derivePriorityNameFromSlip(slip.text);
          const alreadyExists = (cur.criteria || []).some(
            (c) => String(c.name || "").trim().toLowerCase() === critName.toLowerCase(),
          );
          let latestData = null;
          if (!alreadyExists) {
            latestData = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria`, {
              method: "POST",
              body: {
                name: critName,
                description: slip.text.length > critName.length ? slip.text.slice(0, 300) : "",
                weight: cur.mode === "guided" ? 4 : 3,
                is_dealbreaker: slip.kind === "constraint",
              },
            });
          }
          latestData = await api(
            `/api/decisions/${encodeURIComponent(dec.id)}/parked/${encodeURIComponent(slip.id)}`,
            { method: "PATCH", body: { resolved: true } },
          );
          applyParkedBundle(dec.id, latestData);
          refreshDecisions().catch(() => {});
          appHooks.renderWorkbench();
          showToast(
            alreadyExists
              ? "Already in Priorities — slip settled."
              : `Promoted "${critName}" to Priorities.`,
            { tone: "ok" },
          );
        } catch (err) {
          promoteBtn.disabled = false;
          showToast(err.message || "Could not promote slip.", { tone: "danger" });
        }
      },
    });
  } else {
    slipActions.push({
      label: "Reopen",
      icon: "undo",
      ariaLabel: `Reopen: ${slip.text}`,
      onClick: (_ev, reopenBtn) => toggleSettled(reopenBtn),
    });
  }

  slipActions.push({
    label: "Delete",
    icon: "trash",
    variant: "danger",
    ariaLabel: `Delete parked ${meta.label.toLowerCase()}: ${slip.text}`,
    onClick: async (_ev, delBtn) => {
      if (deleting) return;
      deleting = true;
      delBtn.disabled = true;
      try {
        const data = await api(
          `/api/decisions/${encodeURIComponent(dec.id)}/parked/${encodeURIComponent(slip.id)}`,
          { method: "DELETE" },
        );
        applyParkedBundle(dec.id, data);
        refreshDecisions().catch(() => {});
        renderWorriesJarBody(state.currentDecision || data.decision, { force: true });
        ariaNotify("Removed parked slip.");
      } catch (err) {
        deleting = false;
        delBtn.disabled = false;
        showToast(err.message || "Could not remove slip.", { tone: "danger" });
      }
    },
  });

  const actionsBar = createCardActions({
    ariaLabel: `Actions for parked ${meta.label.toLowerCase()}: ${slip.text}`,
    primary: slipActions,
  });

  card.append(bodyRow, actionsBar);
  return card;
}

/**
 * Render the Worries Jar modal form & slips when open and keep the header badge synced.
 * @param {any} dec
 * @param {{ force?: boolean }} [opts]
 */
export function renderWorriesJarBody(dec, { force = false } = {}) {
  const formSlot = $("worries-jar-form-slot");
  const body = $("worries-jar-body");
  const dlg = /** @type {HTMLDialogElement | null} */ ($("worries-jar-dialog"));
  syncWorriesJarHeader(dec);
  if (!dec) {
    if (dlg?.open) closeDialog(dlg);
    if (formSlot) formSlot.replaceChildren();
    if (body) body.replaceChildren();
    state.worriesJarOpen = false;
    return;
  }
  if (!formSlot || !body || (!force && !dlg?.open && !state.worriesJarOpen)) return;

  formSlot.replaceChildren();
  body.replaceChildren();

  const items = Array.isArray(dec.parked) ? dec.parked : [];
  const openItems = items.filter((p) => !p.resolved);
  const settledItems = items.filter((p) => p.resolved);

  // Compact inline capture bar: input + Park side-by-side, type chips underneath
  const form = makeForm("jar-add-form");
  const inputRow = document.createElement("div");
  inputRow.className = "jar-input-row";

  const inputId = `jar-input-${dec.id}`;
  const lbl = document.createElement("label");
  lbl.htmlFor = inputId;
  lbl.className = "visually-hidden";
  lbl.textContent = "Park a worry, unknown, or constraint";

  const textIn = makeInput("text", "Park a worry or unknown...");
  textIn.id = inputId;
  textIn.className = "jar-text-input";

  const submitBtn = document.createElement("button");
  submitBtn.type = "submit";
  submitBtn.className = "btn btn-primary btn-sm jar-submit-btn";
  const submitLbl = document.createElement("span");
  submitLbl.textContent = "Park";
  submitBtn.append(tbIcon("plus", "sm"), submitLbl);

  inputRow.append(lbl, textIn, submitBtn);

  const kindChips = document.createElement("div");
  kindChips.className = "jar-kind-chips";
  kindChips.setAttribute("role", "group");
  kindChips.setAttribute("aria-label", "Parked thought type");
  for (const [kKey, kMeta] of Object.entries(PARKED_KIND_META)) {
    const kb = document.createElement("button");
    kb.type = "button";
    kb.className = "tb-chip";
    kb.dataset.jarKind = kKey;
    kb.setAttribute("aria-pressed", String(state.worriesJarKind === kKey));
    const sp = document.createElement("span");
    sp.textContent = kMeta.label;
    kb.append(sp);
    kb.addEventListener("click", () => {
      state.worriesJarKind = kKey;
      kindChips.querySelectorAll("button").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === kb));
      });
    });
    kindChips.append(kb);
  }

  form.append(inputRow, kindChips);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = textIn.value.trim();
    if (!val) {
      textIn.focus();
      return;
    }
    submitBtn.disabled = true;
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/parked`, {
        method: "POST",
        body: { kind: state.worriesJarKind || "worry", text: val },
      });
      applyParkedBundle(dec.id, data);
      refreshDecisions().catch(() => {});
      renderWorriesJarBody(state.currentDecision || data.decision, { force: true });
      if (window.matchMedia?.("(pointer: fine)")?.matches) {
        $(`jar-input-${dec.id}`)?.focus();
      }
      ariaNotify("Parked in Worries Jar.");
    } catch (err) {
      submitBtn.disabled = false;
      showToast(err.message || "Could not park thought.", { tone: "danger" });
    }
  });
  formSlot.append(form);

  if (openItems.length === 0 && settledItems.length === 0) {
    const empty = document.createElement("p");
    empty.className = "muted tiny jar-empty";
    empty.textContent = "No parked items yet.";
    body.append(empty);
    return;
  }

  if (openItems.length > 0) {
    const grid = document.createElement("div");
    grid.className = "slips-grid";
    for (const slip of openItems) {
      grid.append(buildWorrySlipCard(dec, slip));
    }
    body.append(grid);
  } else {
    const empty = document.createElement("p");
    empty.className = "muted tiny jar-empty";
    empty.textContent = "No open items.";
    body.append(empty);
  }

  if (settledItems.length > 0) {
    const settledDet = document.createElement("details");
    settledDet.className = "tb-disclosure jar-settled-disclosure";
    const firstSettledPreview = String(settledItems[0]?.text || "").trim().slice(0, 42);
    const settledSum = makeDisclosureSummary(`Settled (${settledItems.length})`, firstSettledPreview);
    const settledBody = document.createElement("div");
    settledBody.className = "disclosure-body";
    const settledGrid = document.createElement("div");
    settledGrid.className = "slips-grid";
    for (const slip of settledItems) {
      settledGrid.append(buildWorrySlipCard(dec, slip));
    }
    settledBody.append(settledGrid);
    settledDet.append(settledSum, settledBody);
    body.append(settledDet);
  }
}
