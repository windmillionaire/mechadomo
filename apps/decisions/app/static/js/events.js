/* Decisions — Global Event Wiring, Shell Controls & Keyboard Shortcuts */

import { closeDialog, initShortcutsDialog, openShareModal, showToast } from "toolbox-ui";
import { initAdvisorControllers, renderAdvisorQuickChips } from "./advisor.js";
import { api, refreshDecisions, setCurrentBundle } from "./api.js";
import { onAuthenticated, signOut } from "./auth.js";
import { $ } from "./dom.js";
import {
  initNewDecisionDialog,
  invalidateOutcomeCapsule,
  openNewDecisionDialog,
  renderPairwiseStep,
} from "./modals/dialogs.js";
import { state } from "./state.js";
import { renderCalibrationTab, renderDecisionsList } from "./views/list_calibration.js";
import { printDecisionRecord } from "./views/print_record.js";
import {
  applyUrlHash,
  goToStep,
  renderTemplatesGrid,
  renderWorkbench,
  setActiveTab,
  syncUrlHash,
} from "./views/workbench.js";
import { renderWorriesJarTray } from "./views/worries_jar.js";

let _shortcutsCtrl = null;

export function bindEvents() {
  initNewDecisionDialog();

  _shortcutsCtrl = initShortcutsDialog({
    appShell: $("app-shell"),
    shortcuts: [
      { description: "Toggle AI Adviser", keys: ["Ctrl/Cmd", ".", "or", "a"] },
      { description: "Switch tabs (New / Decisions / Calibration)", keys: ["1", "2", "3"] },
      { description: "New Decision (Autofill / Manual)", keys: ["n"] },
      { description: "Open Settings", keys: [","] },
      { description: "Show keyboard shortcuts", keys: ["?"] },
      { description: "Close dialog / drawer", keys: ["Esc"] },
    ],
  });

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

  // Topbar & quick-start actions
  $("topbar-new-btn").addEventListener("click", () => openNewDecisionDialog({ mode: "autofill" }));
  $("list-new-btn").addEventListener("click", () => openNewDecisionDialog({ mode: "autofill" }));
  $("start-autofill-btn")?.addEventListener("click", () => openNewDecisionDialog({ mode: "autofill" }));

  // Tabs
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".tab-btn"))) {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.tab));
  }
  $("resume-see-all-btn").addEventListener("click", () => setActiveTab("list"));

  // Start form mode selector
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-start-mode]"))) {
    btn.addEventListener("click", () => {
      state.startMode = btn.dataset.startMode || "guided";
      for (const b of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-start-mode]"))) {
        b.setAttribute("aria-pressed", String(b.dataset.startMode === state.startMode));
      }
      renderTemplatesGrid();
    });
  }

  // Start manual guided flow
  $("new-decision-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const dump = $("start-dump").value.trim();
    if (!dump) {
      $("start-dump").focus();
      showToast("Write a short question or thought to begin.");
      return;
    }
    try {
      const data = await api("/api/decisions", {
        method: "POST",
        body: {
          brain_dump: dump,
          mode: state.startMode,
          reversibility: state.startMode === "deep" ? "costly" : "two_way",
          ...(state.startMode === "guided" && dump.length <= 160 && !dump.includes("\n")
            ? { title: dump, brain_dump: "" }
            : {}),
        },
      });
      $("start-dump").value = "";
      setCurrentBundle(data.decision, data.analysis);
      await refreshDecisions();
      renderWorkbench();
      renderAdvisorQuickChips();
      syncUrlHash();
    } catch (err) {
      showToast(err.message || "Could not create decision.");
    }
  });

  // Active decision header buttons
  $("dec-worries-jar-btn")?.addEventListener("click", () => {
    if (!state.currentDecision) return;
    state.worriesJarOpen = !state.worriesJarOpen;
    renderWorriesJarTray($("worries-jar-slot"), state.currentDecision);
  });
  $("dec-share-btn")?.addEventListener("click", () => {
    const dec = state.currentDecision;
    if (!dec) return;
    void openShareModal({
      itemType: "decision",
      itemId: dec.id,
      itemTitle: dec.title,
      itemSubtitle: dec.core_question && dec.core_question !== dec.title ? dec.core_question : "",
      apiFetch: api,
    });
  });
  $("dec-print-btn")?.addEventListener("click", () => {
    if (!state.currentDecision) return;
    printDecisionRecord(state.currentDecision, state.currentAnalysis);
  });
  $("dec-close-btn").addEventListener("click", () => {
    state.currentDecision = null;
    state.currentAnalysis = null;
    renderWorkbench();
    renderAdvisorQuickChips();
    syncUrlHash();
  });
  $("dec-promote-btn").addEventListener("click", async () => {
    if (!state.currentDecision) return;
    const data = await api(`/api/decisions/${encodeURIComponent(state.currentDecision.id)}/promote`, {
      method: "POST",
    });
    setCurrentBundle(data.decision, data.analysis);
    await refreshDecisions();
    renderWorkbench();
    syncUrlHash();
    showToast("Upgraded to Deep Mode (5 steps).");
  });
  $("dec-export-md-btn").addEventListener("click", () => {
    if (!state.currentDecision) return;
    window.location.href = `/api/export?format=md&decision_id=${encodeURIComponent(state.currentDecision.id)}`;
  });

  // Step Prev / Next
  $("step-prev-btn").addEventListener("click", () => {
    if (state.currentDecision) goToStep(Number(state.currentDecision.current_step) - 1);
  });
  $("step-next-btn").addEventListener("click", () => {
    if (state.currentDecision) goToStep(Number(state.currentDecision.current_step) + 1);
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
        await goToStep(nextStep, { bypassPairwiseGuard: true });
        showToast("Priorities ranked — now compare options one factor at a time.");
      } else {
        renderWorkbench();
        showToast("Priorities ranked from your pairwise choices.");
      }
    } catch (err) {
      showToast(err.message || "Could not apply pairwise weights.");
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
      showToast("Check-in saved to Calibration Journal.");
    } catch (err) {
      showToast(err.message || "Could not save check-in.");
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
    if (inEditable || e.metaKey || e.ctrlKey || e.altKey) return;

    if (e.key === "1") {
      setActiveTab("work");
    } else if (e.key === "2") {
      setActiveTab("list");
    } else if (e.key === "3") {
      setActiveTab("journal");
    } else if (e.key === "n") {
      e.preventDefault();
      openNewDecisionDialog({ mode: "autofill" });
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
