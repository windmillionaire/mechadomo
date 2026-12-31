/* Decisions — Worries Jar: Tactile Index-Card Parking Lot & Blind-Spot Capture */

import { ariaNotify, showToast, tbIcon } from "toolbox-ui";
import { api, refreshDecisions, setCurrentBundle } from "../api.js";
import { $, makeForm, makeInput, makeUiIcon, setCountBadge } from "../dom.js";
import { appHooks, state } from "../state.js";

/** @type {Record<string, { label: string, badgeClass: string }>} */
export const PARKED_KIND_META = {
  worry: { label: "Worry", badgeClass: "badge-warm" },
  unknown: { label: "Unknown", badgeClass: "badge-accent" },
  constraint: { label: "Constraint", badgeClass: "badge-danger" },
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
 * Sync the header Worries Jar toggle button and live open-count badge.
 * @param {any} dec
 */
export function syncWorriesJarHeader(dec) {
  const btn = $("dec-worries-jar-btn");
  const countEl = $("dec-worries-count");
  if (!btn || !countEl) return;
  if (!dec) {
    btn.setAttribute("aria-expanded", "false");
    btn.classList.remove("btn-jar-active");
    btn.classList.add("btn-ghost");
    setCountBadge(countEl, 0);
    countEl.hidden = true;
    return;
  }
  const openCount = (dec.parked || []).filter((p) => !p.resolved).length;
  setCountBadge(countEl, openCount);
  countEl.hidden = openCount === 0;
  btn.setAttribute("aria-expanded", String(Boolean(state.worriesJarOpen)));
  btn.classList.toggle("btn-jar-active", Boolean(state.worriesJarOpen));
  btn.classList.toggle("btn-ghost", !state.worriesJarOpen);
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
    state.worriesJarOpen = true;
    state.worriesJarFilter = "open";
    refreshDecisions().catch(() => {});
    appHooks.renderWorkbench();
    ariaNotify("Parked thought added to Worries Jar.");
    showToast("Parked in Worries Jar.");
  } catch (err) {
    showToast(err.message || "Could not park thought.");
  }
}

/**
 * Render the inline Worries Jar parking-lot tray directly beneath the decision header.
 * @param {HTMLElement | null} slot
 * @param {any} dec
 */
export function renderWorriesJarTray(slot, dec) {
  if (!slot) return;
  syncWorriesJarHeader(dec);
  if (!dec || !state.worriesJarOpen) {
    slot.hidden = true;
    slot.replaceChildren();
    return;
  }

  slot.hidden = false;
  slot.replaceChildren();

  const items = Array.isArray(dec.parked) ? dec.parked : [];
  const openItems = items.filter((p) => !p.resolved);
  const settledItems = items.filter((p) => p.resolved);

  const tray = document.createElement("div");
  tray.className = "jar-tray";

  // Header & Filter Chips
  const head = document.createElement("div");
  head.className = "jar-head";

  const headCopy = document.createElement("div");
  const eyebrow = document.createElement("span");
  eyebrow.className = "eyebrow";
  eyebrow.textContent = "Worries Jar · Parking Lot";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent = "Park worries, unknowns, or constraints without leaving this step.";
  headCopy.append(eyebrow, sub);

  const filters = document.createElement("div");
  filters.className = "tb-chip-bar";
  filters.setAttribute("role", "group");
  filters.setAttribute("aria-label", "Filter parked thoughts");

  /** @type {Array<[string, string]>} */
  const filterDefs = [
    ["open", `Open (${openItems.length})`],
    ["worry", "Worry"],
    ["unknown", "Unknown"],
    ["constraint", "Constraint"],
    ["settled", `Settled (${settledItems.length})`],
  ];
  for (const [fKey, fLabel] of filterDefs) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "tb-chip";
    chip.dataset.jarFilter = fKey;
    chip.setAttribute("aria-pressed", String(state.worriesJarFilter === fKey));
    const sp = document.createElement("span");
    sp.textContent = fLabel;
    chip.append(sp);
    chip.addEventListener("click", () => {
      state.worriesJarFilter = fKey;
      renderWorriesJarTray(slot, state.currentDecision || dec);
    });
    filters.append(chip);
  }
  head.append(headCopy, filters);
  tray.append(head);

  // Quick-drop 1-line form (kind segmented control + text input + Park)
  const form = makeForm("jar-add-form");
  const kindSeg = document.createElement("div");
  kindSeg.className = "tb-segmented";
  kindSeg.setAttribute("role", "group");
  kindSeg.setAttribute("aria-label", "Parked thought type");
  for (const [kKey, kMeta] of Object.entries(PARKED_KIND_META)) {
    const kb = document.createElement("button");
    kb.type = "button";
    kb.dataset.jarKind = kKey;
    kb.setAttribute("aria-pressed", String(state.worriesJarKind === kKey));
    const sp = document.createElement("span");
    sp.textContent = kMeta.label;
    kb.append(sp);
    kb.addEventListener("click", () => {
      state.worriesJarKind = kKey;
      kindSeg.querySelectorAll("button").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === kb));
      });
    });
    kindSeg.append(kb);
  }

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

  form.append(kindSeg, lbl, textIn, submitBtn);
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
      if (state.worriesJarFilter === "settled") {
        state.worriesJarFilter = "open";
      }
      refreshDecisions().catch(() => {});
      renderWorriesJarTray(slot, state.currentDecision || data.decision);
      ariaNotify("Parked in Worries Jar.");
    } catch (err) {
      submitBtn.disabled = false;
      showToast(err.message || "Could not park thought.");
    }
  });
  tray.append(form);

  // Filtered index-card slips
  const visible = items.filter((p) => {
    if (state.worriesJarFilter === "open") return !p.resolved;
    if (state.worriesJarFilter === "settled") return Boolean(p.resolved);
    return !p.resolved && p.kind === state.worriesJarFilter;
  });

  if (visible.length === 0) {
    const empty = document.createElement("p");
    empty.className = "muted tiny jar-empty";
    empty.textContent =
      state.worriesJarFilter === "settled"
        ? "No settled slips yet."
        : "No parked thoughts in this view.";
    tray.append(empty);
  } else {
    const grid = document.createElement("div");
    grid.className = "slips-grid";

    for (const slip of visible) {
      const meta = PARKED_KIND_META[slip.kind] || PARKED_KIND_META.worry;
      const card = document.createElement("article");
      card.className = `worry-slip${slip.resolved ? " settled" : ""}`;

      const top = document.createElement("div");
      top.className = "slip-top";

      const badge = document.createElement("span");
      badge.className = `badge ${meta.badgeClass}`;
      const dot = document.createElement("span");
      dot.className = "badge-dot";
      dot.setAttribute("aria-hidden", "true");
      const badgeTxt = document.createElement("span");
      badgeTxt.textContent = meta.label;
      badge.append(dot, badgeTxt);

      const rmBtn = document.createElement("button");
      rmBtn.type = "button";
      rmBtn.className = "btn-icon btn-icon-danger";
      rmBtn.setAttribute("aria-label", `Remove parked ${meta.label.toLowerCase()}: ${slip.text}`);
      rmBtn.title = "Remove slip";
      rmBtn.append(makeUiIcon("close", "ui-icon-sm"));
      rmBtn.addEventListener("click", async () => {
        rmBtn.disabled = true;
        try {
          const data = await api(
            `/api/decisions/${encodeURIComponent(dec.id)}/parked/${encodeURIComponent(slip.id)}`,
            { method: "DELETE" },
          );
          applyParkedBundle(dec.id, data);
          refreshDecisions().catch(() => {});
          renderWorriesJarTray(slot, state.currentDecision || data.decision);
          ariaNotify("Removed parked slip.");
        } catch (err) {
          rmBtn.disabled = false;
          showToast(err.message || "Could not remove slip.");
        }
      });
      top.append(badge, rmBtn);

      const textEl = document.createElement("p");
      textEl.className = "slip-text";
      textEl.textContent = slip.text;

      const foot = document.createElement("div");
      foot.className = "slip-foot";

      const settleBtn = document.createElement("button");
      settleBtn.type = "button";
      settleBtn.className = "btn btn-secondary btn-sm";
      const settleSpan = document.createElement("span");
      settleSpan.textContent = slip.resolved ? "Reopen" : "Mark settled";
      settleBtn.append(settleSpan);
      settleBtn.addEventListener("click", async () => {
        settleBtn.disabled = true;
        try {
          const data = await api(
            `/api/decisions/${encodeURIComponent(dec.id)}/parked/${encodeURIComponent(slip.id)}`,
            { method: "PATCH", body: { resolved: !slip.resolved } },
          );
          applyParkedBundle(dec.id, data);
          refreshDecisions().catch(() => {});
          renderWorriesJarTray(slot, state.currentDecision || data.decision);
          ariaNotify(slip.resolved ? "Slip reopened." : "Slip marked settled.");
        } catch (err) {
          settleBtn.disabled = false;
          showToast(err.message || "Could not update slip.");
        }
      });
      foot.append(settleBtn);

      if (!slip.resolved) {
        const promoteBtn = document.createElement("button");
        promoteBtn.type = "button";
        promoteBtn.className = "btn btn-ghost btn-sm";
        const promSpan = document.createElement("span");
        promSpan.textContent = "Promote to priority";
        promoteBtn.append(promSpan);
        promoteBtn.addEventListener("click", async () => {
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
            );
          } catch (err) {
            promoteBtn.disabled = false;
            showToast(err.message || "Could not promote slip.");
          }
        });
        foot.append(promoteBtn);
      }

      card.append(top, textEl, foot);
      grid.append(card);
    }

    tray.append(grid);
  }

  slot.append(tray);
}
