/* Decisions — Global Event Wiring, Shell Controls & Keyboard Shortcuts */

import { ariaNotify, closeActionMenu, closeDialog, initShortcutsDialog, showToast } from "toolbox-ui";
import { initAdvisorControllers, renderAdvisorQuickChips } from "./advisor.js";
import { api, refreshDecisions, setCurrentBundle } from "./api.js";
import { onAuthenticated, signOut } from "./auth.js";
import { $ } from "./dom.js";
import {
  initItemEditDialog,
  initNewDecisionDialog,
  invalidateOutcomeCapsule,
  openNewDecisionDialog,
  renderPairwiseStep,
} from "./modals/dialogs.js";
import { runtime, state } from "./state.js";
import { renderCalibrationTab, renderDecisionsList } from "./views/list_calibration.js";
import {
  advanceToNextStep,
  applyUrlHash,
  goToStep,
  renderWorkbench,
  setActiveTab,
} from "./views/workbench.js";
import { initWorriesJarDialog, openWorriesJarDialog } from "./views/worries_jar.js";

let _shortcutsCtrl = null;

function isActionMenuOpen() {
  const pop = document.querySelector(".tb-action-menu");
  if (!pop) return false;
  try {
    if (pop.matches(":popover-open")) return true;
  } catch {
    // ignore unsupported selector
  }
  return pop.classList.contains(":popover-open");
}

function isSuitePopoverOpen() {
  const pop = document.querySelector(".suite-popover");
  if (!pop) return false;
  try {
    if (pop.matches(":popover-open")) return true;
  } catch {
    // ignore unsupported selector
  }
  return pop.classList.contains(":popover-open");
}

function handlePrimaryNav(tab) {
  if (tab === "list") {
    setActiveTab("list", { closeDecision: true });
    renderAdvisorQuickChips();
  } else if (tab === "journal") {
    setActiveTab("journal");
  }
}

export function bindEvents() {
  initNewDecisionDialog();
  initItemEditDialog();
  initWorriesJarDialog();

  _shortcutsCtrl = initShortcutsDialog({
    appShell: $("app-shell"),
    shortcuts: [
      { description: "Toggle AI Advisor", keys: ["Ctrl/Cmd", ".", "or", "a"] },
      { description: "Switch sections (Decisions / Calibration)", keys: ["1", "2"] },
      { description: "New Decision", keys: ["n"] },
      { description: "Open Settings", keys: [","] },
      { description: "Show keyboard shortcuts", keys: ["?"] },
      { description: "Close dialog / drawer", keys: ["Esc"] },
    ],
  });

  // Dismiss shared card overflow menus on Esc even when focus stays on the trigger button
  document.addEventListener(
    "keydown",
    (e) => {
      if (e.key === "Escape" && isActionMenuOpen()) {
        e.preventDefault();
        e.stopPropagation();
        closeActionMenu({ restoreFocus: true });
      }
    },
    true,
  );

  const suiteMenu = $("suite-menu");
  if (suiteMenu) {
    suiteMenu.addEventListener("tb-shortcuts", () => _shortcutsCtrl?.open());
    suiteMenu.addEventListener("tb-logout", () => signOut());
  }

  initAdvisorControllers();

  // Dev login
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const payload = await api("/api/auth/dev", { method: "POST", allowUnauth: true });
      await onAuthenticated(payload);
    } catch (err) {
      const errEl = $("auth-error");
      errEl.textContent = err.message || "Local dev login failed.";
      errEl.hidden = false;
    }
  });

  // Topbar & list New Decision actions
  $("topbar-new-btn").addEventListener("click", () => openNewDecisionDialog());
  $("list-new-btn").addEventListener("click", () => openNewDecisionDialog());

  // Primary navigation: Desktop topbar segmented switch & Mobile bottom nav
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll(".nav-switch-btn, .mobile-nav-btn")
  )) {
    btn.addEventListener("click", () => handlePrimaryNav(btn.dataset.tab || "list"));
  }

  // Active decision context bar buttons
  $("dec-worries-jar-btn")?.addEventListener("click", () => {
    if (!state.currentDecision) return;
    openWorriesJarDialog(state.currentDecision);
  });
  $("dec-close-btn").addEventListener("click", () => {
    setActiveTab("list", { closeDecision: true });
    renderAdvisorQuickChips();
  });

  // Step Prev / Next (Back never fires AI; Next is the explicit AI-kicker-offer when needed)
  $("step-prev-btn").addEventListener("click", () => {
    if (state.currentDecision) goToStep(Number(state.currentDecision.current_step) - 1, { triggerAi: false });
  });
  $("step-next-btn").addEventListener("click", () => {
    void advanceToNextStep();
  });
  $("step-reopen-btn").addEventListener("click", async () => {
    const dec = state.currentDecision;
    if (!dec) return;
    const btn = /** @type {HTMLButtonElement} */ ($("step-reopen-btn"));
    btn.disabled = true;
    try {
      state.commitChosenManually = false;
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/reopen`, { method: "POST" });
      setCurrentBundle(data.decision, data.analysis);
      await refreshDecisions();
      renderWorkbench();
    } catch (err) {
      showToast(err.message || "Could not reopen decision.", { tone: "danger" });
    } finally {
      btn.disabled = false;
    }
  });
  $("step-done-btn").addEventListener("click", () => {
    setActiveTab("list", { closeDecision: true });
    renderAdvisorQuickChips();
  });

  // Decisions list filters & search
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-list-filter]"))) {
    btn.addEventListener("click", () => {
      state.listFilter = btn.dataset.listFilter || "all";
      for (const b of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-list-filter]"))) {
        b.setAttribute("aria-pressed", String(b.dataset.listFilter === state.listFilter));
      }
      renderDecisionsList();
    });
  }
  $("list-search-input").addEventListener("input", (e) => {
    const target = /** @type {HTMLInputElement | null} */ (e.target);
    state.listSearch = target?.value || "";
    renderDecisionsList();
  });

  // Pairwise dialog controls
  $("pairwise-back-btn").addEventListener("click", () => {
    if (state.pairwise && state.pairwise.index > 0) {
      state.pairwise.index -= 1;
      renderPairwiseStep();
    }
  });
  $("pairwise-apply-btn").addEventListener("click", async () => {
    const pw = state.pairwise;
    if (!pw) return;
    try {
      const comparisons = pw.pairs.map((p) => ({
        a: p.a.id,
        b: p.b.id,
        winner: p.winner || "tie",
      }));
      const data = await api(`/api/decisions/${encodeURIComponent(pw.decisionId)}/criteria/pairwise`, {
        method: "POST",
        body: { comparisons },
      });
      setCurrentBundle(data.decision, data.analysis);
      const nextStep = pw.advanceToStep;
      closeDialog($("pairwise-dialog"), "ok");
      if (nextStep) {
        await goToStep(nextStep, { triggerAi: false });
      } else {
        renderWorkbench();
      }
      ariaNotify("Priorities ranked from your pairwise choices.");
    } catch (err) {
      showToast(err.message || "Could not apply pairwise weights.", { tone: "danger" });
    }
  });

  // Outcome check-in dialog
  $("outcome-dialog")?.addEventListener("close", () => {
    invalidateOutcomeCapsule();
  });
  document.querySelectorAll("[data-outcome-rating]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-outcome-rating]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
    });
  });
  document.querySelectorAll("[data-worry-happened]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-worry-happened]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
    });
  });
  $("outcome-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const decId = $("outcome-decision-id").value;
    const ratingBtn = /** @type {HTMLElement | null} */ (
      document.querySelector('[data-outcome-rating][aria-pressed="true"]')
    );
    const worryBtn = /** @type {HTMLElement | null} */ (
      document.querySelector('[data-worry-happened][aria-pressed="true"]')
    );
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(decId)}/outcomes`, {
        method: "POST",
        body: {
          outcome_rating: ratingBtn?.dataset.outcomeRating || "glad",
          worry_happened: worryBtn?.dataset.worryHappened || "no",
          takeaway: $("outcome-takeaway").value.trim(),
        },
      });
      if (state.currentDecision?.id === decId) {
        setCurrentBundle(data.decision, data.analysis);
        renderWorkbench();
      }
      state.calibration = data.calibration;
      closeDialog($("outcome-dialog"), "ok");
      await refreshDecisions();
      renderCalibrationTab();
      ariaNotify("Check-in saved to Calibration Journal.");
    } catch (err) {
      showToast(err.message || "Could not save check-in.", { tone: "danger" });
    }
  });

  // Global keyboard shortcuts (guarded — advisor a / Cmd+., Settings ,, and ? handled by shared controllers)
  document.addEventListener("keydown", (e) => {
    const appShell = $("app-shell");
    if (appShell?.hidden) return;
    const targetEl = e.target instanceof HTMLElement ? e.target : null;
    const tag = (targetEl?.tagName || "").toLowerCase();
    const inEditable =
      tag === "input" || tag === "textarea" || tag === "select" || Boolean(targetEl?.isContentEditable);
    if (document.querySelector("dialog:modal")) return;

    if (e.key === "Escape") {
      if (isActionMenuOpen() || isSuitePopoverOpen()) return;
      if (runtime.advisorDrawer?.isOpen() && (!inEditable || Boolean(targetEl?.closest?.("#advisor-pane")))) {
        e.preventDefault();
        runtime.advisorDrawer.setOpen(false, { restoreFocus: true });
      }
      return;
    }

    if (inEditable || e.metaKey || e.ctrlKey || e.altKey) return;

    if (e.key === "1") {
      handlePrimaryNav("list");
    } else if (e.key === "2") {
      handlePrimaryNav("journal");
    } else if (e.key === "n") {
      e.preventDefault();
      openNewDecisionDialog();
    }
  });

  let lastNavUrl = "";
  let navDedupeTimer = 0;
  const onHistoryNav = () => {
    const cur = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    if (cur === lastNavUrl) return;
    lastNavUrl = cur;
    clearTimeout(navDedupeTimer);
    navDedupeTimer = window.setTimeout(() => {
      lastNavUrl = "";
    }, 0);
    applyUrlHash({ resetDefaults: true });
  };
  window.addEventListener("popstate", onHistoryNav);
  window.addEventListener("hashchange", onHistoryNav);
}
