import {
  confirmDialog,
  flashAutofilled as sharedFlashAutofilled,
  showToast as sharedShowToast,
  tbIcon,
} from "toolbox-ui";
import { state } from "./state.js";

/** @param {string} id @returns {any} */
export const $ = (id) => document.getElementById(id);

export function isTypingTarget(el) {
  if (!el || !(el instanceof HTMLElement)) return false;
  return Boolean(el.closest("input, textarea, select, [contenteditable='true'], [contenteditable='']"));
}

export function llcLabel() {
  const raw = state.overview?.settings?.llc_label;
  return (typeof raw === "string" && raw.trim()) ? raw.trim() : "LLC";
}

export function scopeLabel(scope) {
  return scope === "llc" ? llcLabel() : (scope === "personal" ? "Personal" : "Any");
}

const BADGE_ACRONYMS = new Set(["cc", "atm", "ach", "irs", "ai", "csv", "ytd", "fi", "usd"]);

export function formatBadgeLabel(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  return s
    .replaceAll("_", " ")
    .split(/\s+/)
    .map((word) => {
      const low = word.toLowerCase();
      if (low === "llc") return llcLabel();
      if (BADGE_ACRONYMS.has(low)) return low.toUpperCase();
      return word.charAt(0).toUpperCase() + word.slice(1).toLowerCase();
    })
    .join(" ");
}

export function syncEntityLabels() {
  const lbl = llcLabel();
  const scopeBtn = $("scope-llc-btn");
  if (scopeBtn) scopeBtn.textContent = lbl;
  const splitTitle = $("split-card-title");
  if (splitTitle) splitTitle.textContent = `Personal vs. ${lbl} Breakdown`;
  const trendBtn = $("trend-entity-btn");
  if (trendBtn) trendBtn.textContent = `Personal vs. ${lbl}`;
  const qpBase = $("quick-prompt-baseline");
  if (qpBase) {
    qpBase.dataset.quickPrompt = `Break down my true baseline annual living spend (Personal vs. ${lbl}) excluding one-offs and taxes, and highlight the biggest drivers.`;
  }
  const qpRun = $("quick-prompt-runway");
  if (qpRun) {
    qpRun.textContent = `Runway & ${lbl} impact`;
    qpRun.dataset.quickPrompt = `Using my Portfolio Planner net worth and fixed-income runway, compare my implied withdrawal rate and runway with vs. without ${lbl} spend.`;
  }
  const rulesScopeOpt = $("rules-scope-llc-opt");
  if (rulesScopeOpt) rulesScopeOpt.textContent = lbl;
  const accScopeOpt = $("acc-scope-llc-opt");
  if (accScopeOpt) accScopeOpt.textContent = lbl;
  const catScopeOpt = $("cat-scope-llc-opt");
  if (catScopeOpt) catScopeOpt.textContent = lbl;
  const ruleScopeOpt = $("rule-acct-scope-llc-opt");
  if (ruleScopeOpt) ruleScopeOpt.textContent = `${lbl} Only`;
  const ruleEntityScopeOpt = $("rule-entity-scope-llc-opt");
  if (ruleEntityScopeOpt) ruleEntityScopeOpt.textContent = `Force ${lbl}`;
  const txAddLlcOpt = $("tx-add-scope-llc-opt");
  if (txAddLlcOpt) txAddLlcOpt.textContent = lbl;
  const txEditLlcBtn = $("tx-edit-scope-llc-btn");
  if (txEditLlcBtn) (txEditLlcBtn.querySelector("span") || txEditLlcBtn).textContent = lbl;
  const bulkLlcBtn = $("tx-bulk-scope-llc-btn");
  if (bulkLlcBtn) bulkLlcBtn.textContent = lbl;
  const accSub = $("accounts-subtitle");
  if (accSub) accSub.textContent = `Default Personal vs. ${lbl} scope for each bank or card`;
  const runwayAskBtn = $("portfolio-runway-ask-btn");
  if (runwayAskBtn) {
    runwayAskBtn.replaceChildren();
    const lblSpan = document.createElement("span");
    lblSpan.textContent = `Analyze Runway & ${lbl}`;
    runwayAskBtn.append(tbIcon("robot"), lblSpan);
  }
}

export function showToast(message, optsOrDuration = {}) {
  const opts = typeof optsOrDuration === "number"
    ? { durationMs: optsOrDuration }
    : (optsOrDuration || {});
  const { undoLabel = "Undo", onUndo = null, durationMs = 5000, tone = "accent" } = opts;
  const mappedTone = tone === "info" ? "accent" : tone;
  return sharedShowToast(message, {
    tone: mappedTone,
    durationMs,
    undoLabel: typeof onUndo === "function" ? undoLabel : "",
    onUndo: typeof onUndo === "function"
      ? async () => {
        try {
          await onUndo();
        } catch (err) {
          sharedShowToast(err?.message || "Undo failed.", { tone: "danger" });
        }
      }
      : null,
  });
}

export function confirmAction({
  title = "Confirm action",
  body = "",
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  danger = false,
} = {}) {
  return confirmDialog({ title, message: body, confirmLabel, cancelLabel, danger });
}

export function flashAutofilled(...elements) {
  sharedFlashAutofilled(elements.filter(Boolean));
}

export function localIsoDate(offsetDays = 0) {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export function formatMonthLabel(ym) {
  if (!ym || ym.length < 7) return ym || "";
  const [y, m] = ym.split("-").map(Number);
  if (!y || !m) return ym;
  return new Date(y, m - 1, 1).toLocaleDateString("en-US", { month: "long", year: "numeric" });
}

export function monthDateBounds(ym) {
  if (!ym || ym.length !== 7) return null;
  const [y, m] = ym.split("-").map(Number);
  if (!y || !m) return null;
  const lastDay = new Date(y, m, 0).getDate();
  const mm = String(m).padStart(2, "0");
  return {
    date_from: `${y}-${mm}-01`,
    date_to: `${y}-${mm}-${String(lastDay).padStart(2, "0")}`,
  };
}
